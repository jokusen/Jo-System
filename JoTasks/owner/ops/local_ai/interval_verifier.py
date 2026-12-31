"""Bounded functional verifier. Run real model source ONLY inside the OS sandbox.

Direct verify() in unit tests is restricted to authored fixtures, never model output.
No source program inherits the verifier's imports or output handles in its globals.
"""
import ast,copy,hashlib,json,random,sys
ALLOWED={'sorted':sorted,'len':len,'type':type,'isinstance':isinstance,'ValueError':ValueError,
         'range':range,'all':all,'any':any,'min':min,'max':max,'list':list,'tuple':tuple,
         'enumerate':enumerate,'zip':zip,'int':int,'bool':bool}
def audit(source):
 if type(source) is not str or not 1<=len(source.encode())<=4096:raise ValueError('SIZE')
 tree=ast.parse(source);nodes=list(ast.walk(tree))
 if len(nodes)>512 or len(tree.body)!=1:raise ValueError('STRUCTURE')
 fn=tree.body[0]
 if (type(fn) is not ast.FunctionDef or fn.name!='merge_intervals' or fn.decorator_list or fn.returns
     or getattr(fn,'type_params',[]) or ast.dump(fn.args)!=ast.dump(ast.parse('def merge_intervals(intervals): pass').body[0].args)):
  raise ValueError('FUNCTION')
 for node in nodes:
  if isinstance(node,(ast.Import,ast.ImportFrom,ast.ClassDef,ast.Global,ast.Nonlocal,ast.AsyncFunctionDef,ast.Yield,ast.YieldFrom,ast.Match)):
   raise ValueError('FORBIDDEN_NODE')
  if isinstance(node,ast.FunctionDef) and node is not fn:raise ValueError('NESTED_FUNCTION')
  if isinstance(node,ast.Name) and node.id.startswith('_'):raise ValueError('PRIVATE_NAME')
  if isinstance(node,ast.Name) and isinstance(node.ctx,ast.Store) and node.id in ALLOWED:raise ValueError('BUILTIN_SHADOW')
  if isinstance(node,ast.arg) and node.arg in ALLOWED:raise ValueError('BUILTIN_SHADOW')
  if isinstance(node,ast.ExceptHandler) and node.name in ALLOWED:raise ValueError('BUILTIN_SHADOW')
  if isinstance(node,ast.Attribute) and not (isinstance(node.value,ast.Name) and node.attr in ('append','copy','sort')):
   raise ValueError('ATTRIBUTE')
  if isinstance(node,ast.Call):
   if isinstance(node.func,ast.Name):
    if node.func.id not in ALLOWED:raise ValueError('CALL')
    if node.func.id=='type' and (len(node.args)!=1 or node.keywords or isinstance(node.args[0],ast.Starred)):raise ValueError('TYPE_CONSTRUCTION')
   elif not isinstance(node.func,ast.Attribute):raise ValueError('INDIRECT_CALL')
 compile(tree,'intervals.py','exec')
 return tree

def verify(source):
 tree=audit(source);scope={'__builtins__':ALLOWED.copy()}
 exec(compile(tree,'intervals.py','exec'),scope)
 fn=scope['merge_intervals'];count=0
 def check(value,expected):
  nonlocal count
  before=copy.deepcopy(value);result=fn(value)
  assert value==before,'INPUT_MUTATION'
  assert result is not value,'OUTPUT_ALIAS'
  assert all(pair is not original for pair in result for original in value),'INNER_OUTPUT_ALIAS'
  assert type(result) is list and all(type(pair) is list and len(pair)==2 and all(type(n) is int for n in pair) for pair in result),'RESULT_TYPE'
  assert result==expected,'RESULT'
  count+=1
 for value,expected in [([],[]),([[3,4],[1,2]],[[1,4]]),([[1,2],[4,6]],[[1,2],[4,6]]),
     ([[1,10],[2,3],[1,10]],[[1,10]]),([[-3,-2],[-1,1]], [[-3,1]]),
     ([[0,0],[0,0]],[[0,0]]),([[1000000,1000000],[-1000000,-1000000]],[[-1000000,-1000000],[1000000,1000000]]),
     ([[-1000000,1000000]],[[-1000000,1000000]])]:check(copy.deepcopy(value),expected)
 check([[0,0] for unused in range(128)],[[0,0]])
 check([[3*n,3*n] for n in range(128)],[[3*n,3*n] for n in range(128)])
 rng=random.Random(1792933000)
 for unused in range(128):
  value=[];points=set()
  for unused2 in range(rng.randrange(9)):
   a,b=sorted([rng.randrange(-20,21),rng.randrange(-20,21)])
   value.append([a,b]);points.update(range(a,b+1))
  # Independent finite-set oracle, not the usual interval-sorting algorithm.
  expected=[]
  for n in sorted(points):
   if expected and n==expected[-1][1]+1:expected[-1][1]=n
   else:expected.append([n,n])
  check(value,expected)
 invalid=[None,1,'x',{},(),([1,2],),[[1]],[[1,2,3]],[(1,2)],[[2,1]],
          [[True,2]],[[0,False]],[[1.0,2]],[[1,'2']],[[None,2]],
          [[-1000001,0]],[[0,1000001]],[[0,1]]*129,[[0,1],None]]
 for value in invalid:
  before=copy.deepcopy(value)
  try:fn(value)
  except ValueError:pass
  else:raise AssertionError('INVALID_INPUT_NOT_REJECTED')
  assert value==before,'INVALID_INPUT_MUTATION'
  count+=1
 return {'schema':'jotasks-interval-functional-v1','functional_pass':True,'cases':count,
         'source_sha256':hashlib.sha256(source.encode()).hexdigest()}
if __name__=='__main__':
 try:
  assert len(sys.argv)==2
  with open(sys.argv[1],'rb') as stream:raw=stream.read(4097)
  report=verify(raw.decode());print(json.dumps(report,sort_keys=True))
 except Exception as error:
  print(json.dumps({'schema':'jotasks-interval-functional-v1','functional_pass':False,'error_class':type(error).__name__}));raise SystemExit(1)
