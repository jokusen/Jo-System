// Public adaptation of the existing JoMCP stdio facade. It exposes only
// the aggregate status file chosen by the local launcher, never a tool path.
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { ListToolsRequestSchema, CallToolRequestSchema } from "@modelcontextprotocol/sdk/types.js";
import { constants, openSync, fstatSync, readSync, closeSync, lstatSync, realpathSync } from "node:fs";
import { resolve } from "node:path";

const tasks=["queued","running","done","failed","paused","cancelled"];
const data=["READY","RUNNING","CONTINUE","DONE","RETRY","WAIT_MEDIA",
            "WAIT_APPROVAL","WAIT_PROOF","WAIT_RESOURCES"];
const services=["jotasks","jocontrol","health","jodata_timer"];
const serviceStates=new Set(["active","inactive","activating","deactivating",
                             "failed","reloading","maintenance"]);
const exact=(v,keys)=>v!==null&&typeof v==="object"&&!Array.isArray(v)
    &&Object.keys(v).length===keys.length&&keys.every(k=>Object.hasOwn(v,k));
const number=(n,max=1000000)=>Number.isSafeInteger(n)&&n>=0&&n<=max;
const counts=(v,keys)=>exact(v,keys)&&keys.every(k=>number(v[k]))
    &&keys.reduce((sum,k)=>sum+v[k],0)<=1000000;
function validate(v,now){
    if(!exact(v,["schema","mode","observed_at","jotasks","jodata",
                 "active_or_pending_grants","services","free_mib"])
        ||v.schema!=="jomcp-status-v1"||v.mode!=="read_only_snapshot"
        ||!number(v.observed_at,Number.MAX_SAFE_INTEGER)
        ||now-v.observed_at<0||now-v.observed_at>=120
        ||!counts(v.jotasks,tasks)||!counts(v.jodata,data)
        ||!number(v.active_or_pending_grants)
        ||!exact(v.services,services)||!services.every(k=>serviceStates.has(v.services[k]))
        ||!number(v.free_mib,Number.MAX_SAFE_INTEGER))throw Error("STATUS_UNAVAILABLE");
    return v;
}
// Only the canonical native compact sorted JSON is accepted. Duplicate
// fields, noncanonical numbers and malformed UTF-8 cannot be normalized into
// a valid report by JSON.parse. Accept the collector's optional trailing LF.
function decode(raw){
    let text=new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(raw);
    if(text.endsWith("\n"))text=text.slice(0,-1);
    const value=validate(JSON.parse(text),Math.floor(Date.now()/1000));
    const canonical=JSON.stringify(value,(_key,v)=>v&&typeof v==="object"&&!Array.isArray(v)
        ?Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
    if(text!==canonical)throw Error("STATUS_UNAVAILABLE");
    return value;
}
const fields=["dev","ino","uid","mode","nlink","size","mtimeNs","ctimeNs"];
const same=(a,b)=>fields.every(k=>a[k]===b[k]);

function readStatus(path){
    if(realpathSync(path)!==path)throw Error("STATUS_UNAVAILABLE");
    const fd=openSync(path,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
    try{
        const before=fstatSync(fd,{bigint:true});
        if(!before.isFile()||before.uid!==BigInt(process.getuid())||before.nlink!==1n
            ||(before.mode&0o777n)!==0o600n||before.size<1n||before.size>4096n)
            throw Error("STATUS_UNAVAILABLE");
        const buf=Buffer.alloc(4097);
        let n=0;
        while(n<buf.length){
            const got=readSync(fd,buf,n,buf.length-n,null);
            if(!got)break;
            n+=got;
        }
        const after=fstatSync(fd,{bigint:true});
        if(BigInt(n)!==before.size||n>4096||!same(before,after)
            ||realpathSync(path)!==path||!same(after,lstatSync(path,{bigint:true})))
            throw Error("STATUS_UNAVAILABLE");
        return decode(buf.subarray(0,n));
    }finally{closeSync(fd);}
}

// Supported only on POSIX hosts with meaningful owner/mode and no-follow
// checks. Explicit launch argument, not user-supplied tool input.
if(process.argv.length!==3||typeof process.getuid!=="function"
    ||typeof constants.O_NOFOLLOW!=="number"||typeof constants.O_NONBLOCK!=="number"){
    console.error("Specify one private local status file on a supported POSIX host.");
    process.exit(2);
}
const path=resolve(process.argv[2]);
const server=new Server({name:"jomcp-status",version:"0.1.0"},{capabilities:{tools:{}}});
server.setRequestHandler(ListToolsRequestSchema,async()=>({tools:[{
    name:"get_system_status",
    description:"Read the bounded, sanitized local JoTasks/JoData status snapshot (not live commands or an execution grant).",
    inputSchema:{type:"object",properties:{},additionalProperties:false},
    annotations:{readOnlyHint:true,destructiveHint:false,idempotentHint:true,openWorldHint:false}
}]}));
const denied=()=>({isError:true,content:[{type:"text",text:"STATUS_UNAVAILABLE_OR_UNSUPPORTED_REQUEST"}]});
server.setRequestHandler(CallToolRequestSchema,async({params})=>{
    if(params.name!=="get_system_status"||!exact(params.arguments??{},[]))return denied();
    try{return {content:[{type:"text",text:JSON.stringify(readStatus(path))}]};}
    catch{return denied();}
});
await server.connect(new StdioServerTransport());
