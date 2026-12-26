import assert from "node:assert/strict";
import { test } from "node:test";
import { spawnSync } from "node:child_process";
import { mkdtempSync, writeFileSync, chmodSync, unlinkSync, symlinkSync, rmSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const server=fileURLToPath(new URL("./status_server.mjs",import.meta.url));
const canonical=value=>JSON.stringify(value,(_key,v)=>v&&typeof v==="object"&&!Array.isArray(v)
    ?Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
function fixture(age=0){
    return {schema:"jomcp-status-v1",mode:"read_only_snapshot",observed_at:Math.floor(Date.now()/1000)-age,
        jotasks:{queued:1,running:0,done:2,failed:0,paused:0,cancelled:0},
        jodata:{READY:0,RUNNING:0,CONTINUE:1,DONE:0,RETRY:0,WAIT_MEDIA:0,WAIT_APPROVAL:0,WAIT_PROOF:0,WAIT_RESOURCES:1},
        active_or_pending_grants:0,services:{jotasks:"active",jocontrol:"active",health:"failed",jodata_timer:"active"},free_mib:42};
}

test("actual MCP stdio client lists just one read-only tool and validates its response", {timeout:15000}, async()=>{
    const directory=mkdtempSync(join(tmpdir(),"jomcp-status-test-"));
    const path=join(directory,"status.json");
    const replace=raw=>{writeFileSync(path,raw,{mode:0o600});chmodSync(path,0o600);};
    // Build the first report through the actual public Python exporter.
    const expected=fixture();
    const meta=join(directory,"metadata.json");
    writeFileSync(meta,JSON.stringify({observed_at:expected.observed_at,services:expected.services,free_mib:42}));
    const tasks=join(directory,"tasks.sqlite"),data=join(directory,"data.sqlite");
    const make=spawnSync("python3",["-B","-c",`
import sqlite3,sys
with sqlite3.connect(sys.argv[1]) as db:
    db.executescript("create table jobs(status text); insert into jobs values ('queued'),('done'),('done'); create table project_development_permissions(active integer,revoke_pending integer);")
with sqlite3.connect(sys.argv[2]) as db:
    db.executescript("create table jobs(state text); insert into jobs values ('CONTINUE'),('WAIT_RESOURCES');")
`,tasks,data],{encoding:"utf8"});
    assert.equal(make.status,0,make.stderr);
    const exported=spawnSync("python3",["-B","-m","JoMCP.status_snapshot","export",tasks,data,meta],
        {cwd:fileURLToPath(new URL("../",import.meta.url)),encoding:"utf8"});
    assert.equal(exported.status,0,exported.stderr);
    const value=JSON.parse(exported.stdout);assert.deepEqual(value,expected);
    const candidate=join(directory,"candidate.json");
    writeFileSync(candidate,exported.stdout,{mode:0o600});
    const refreshed=spawnSync("python3",["-B","-m","JoMCP.status_refresh",candidate,directory],
        {cwd:fileURLToPath(new URL("../",import.meta.url)),encoding:"utf8"});
    assert.equal(refreshed.status,0,refreshed.stderr);
    assert.equal(refreshed.stdout.trim(),"UPDATED");
    const client=new Client({name:"synthetic-client",version:"0.1.0"});
    const transport=new StdioClientTransport({command:process.execPath,args:[server,path],stderr:"ignore"});
    try {
        await client.connect(transport);
        const tools=(await client.listTools()).tools;
        assert.equal(tools.length,1);
        assert.equal(tools[0].name,"get_system_status");
        assert.equal(tools[0].annotations.readOnlyHint,true);
        const call=(args={})=>client.callTool({name:"get_system_status",arguments:args});
        let result=await call();
        assert.equal(result.isError??false,false);
        assert.deepEqual(JSON.parse(result.content[0].text),value);
        assert.equal(readFileSync(path,"utf8"),canonical(value));
        assert.equal((await call({path:"/other/file"})).isError,true);
        assert.equal((await client.callTool({name:"start_task",arguments:{}})).isError,true);
        for(const raw of [canonical(fixture(120)),canonical(fixture(-100)),
            canonical({...fixture(),free_mib:true}),canonical({...fixture(),private_data:"secret"}),
            canonical(fixture()).replace('"free_mib":42','"free_mib":1,"free_mib":42'),
            "{", " ".repeat(4097)]){
            replace(raw);result=await call();assert.equal(result.isError,true);
            assert.equal(result.content[0].text,"STATUS_UNAVAILABLE_OR_UNSUPPORTED_REQUEST");
        }
        replace(canonical(fixture()));chmodSync(path,0o644);
        assert.equal((await call()).isError,true);
        chmodSync(path,0o600);
        const other=join(directory,"other.json");writeFileSync(other,canonical(fixture()),{mode:0o600});
        unlinkSync(path);symlinkSync(other,path);
        assert.equal((await call()).isError,true);
        unlinkSync(path);replace(canonical(fixture()));
        assert.equal((await call()).isError??false,false);
    } finally {await client.close();rmSync(directory,{recursive:true,force:true});}
});
