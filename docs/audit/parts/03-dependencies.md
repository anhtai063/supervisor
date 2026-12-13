# 03 — Audit đồ thị phụ thuộc

## Tóm tắt

- Production Python có 41 module phẳng ở src và một module trong src/reviewer. Đồ thị tĩnh ghi 95 cạnh giữa module phẳng và 0 cạnh từ production đến tests.
- Tính cả import trong hàm và nhánh điều kiện, có một SCC gồm Portal Activation, Setup Jobs và Setup Worker. Chỉ xét import trực tiếp ở top level thì không thấy chu trình.
- Hard rules cần kiểu kết quả từ Verifier. Engine, managed workflow và persistence cùng dùng tên riêng rules._HALT.
- Managed workflow, Portal Activation và Preflight có điểm phụ thuộc trực tiếp vào adapter cụ thể. ManagedRouter, WorkflowOperations và DecisionProvider đã có Protocol.
- Đồ thị chỉ đo import Python viết tĩnh. Web Admin và Reviewer Worker giao tiếp qua HTTP/MCP, được đối chiếu riêng.

## Phát hiện

| ID | Phân loại | Mô tả | Bằng chứng file:dòng | Tự tin |
|---|---|---|---|---|
| DEP-001 | [SỰ THẬT] | 41 module Python ở gốc src có 95 cạnh import nội bộ có hướng. Các tên phẳng như auth, verifier và project_registry không mang namespace nghiệp vụ. | src/server.py:20, src/managed_runtime.py:13, src/project_routing.py:10, A1/P1 | cao |
| DEP-002 | [SỰ THẬT] | Portal Activation và Setup Jobs phụ thuộc hai chiều. Khi đổi cấu hình agent, portal gọi cancel_queued. Khi chạy setup step 6, Setup Jobs gọi verify_onboarding. Cả hai là import trong hàm. | src/portal_activation.py:193, src/portal_activation.py:194, src/setup_jobs.py:428, src/setup_jobs.py:445, A1/P2 | cao |
| DEP-003 | [SỰ THẬT] | SCC đầy đủ gồm Portal Activation, Setup Jobs và Setup Worker. Setup Jobs kéo vào Setup Worker ở nhánh __main__, còn Setup Worker import Setup Jobs ở cấp module. Chỉ xét import top-level trực tiếp thì không có SCC nhiều module. | src/setup_jobs.py:495, src/setup_worker.py:19, src/portal_activation.py:194, src/setup_jobs.py:429, A1/P2 | cao |
| DEP-004 | [NHẬN ĐỊNH] | Hai import ngược của luồng onboarding là bằng chứng ranh giới hiện tại không có chiều rõ ràng. Đồ thị tĩnh chưa chứng minh lỗi circular import ở startup. Cạnh CLI cần phân biệt với cạnh use case chạy thực. | src/portal_activation.py:194, src/setup_jobs.py:429, src/setup_jobs.py:495, A1/P2 | cao |
| DEP-005 | [SỰ THẬT] | Module hard rules import VerifyResult từ chính module Verifier, nơi dùng subprocess, isolated executor và adapter Windows Job. | src/rules.py:20, src/rules.py:152, src/verifier.py:15, src/verifier.py:24, src/verifier.py:30, src/verifier.py:55, A1/P3 | cao |
| DEP-006 | [NHẬN ĐỊNH] | Hướng rules → verifier gắn hợp đồng của hard rules với module chạy lệnh/Git. Cần đánh giá tách nơi sở hữu hợp đồng VerifyResult nếu đặt hard rules vào domain. | src/rules.py:20, src/rules.py:152, src/verifier.py:55, src/verifier.py:143, A1/P3 | cao |
| DEP-007 | [SỰ THẬT] | Engine, Managed Workflow và Managed Report Storage truy cập trực tiếp rules._HALT, một tên riêng theo quy ước Python. Không thấy import trực tiếp tên riêng qua from-import trong production bằng AST. | src/engine.py:212, src/engine.py:264, src/engine.py:471, src/managed_workflow.py:254, src/managed_report_storage.py:21, A1/P3 | cao |
| DEP-008 | [SỰ THẬT] | ManagedWorkflowOperations dùng ManagedReportStorage và work item giữ Verifier cụ thể. ProjectRouter có Protocol WorkflowOperations và nhận ProjectRegistry cụ thể. | src/managed_workflow.py:16, src/managed_workflow.py:22, src/managed_workflow.py:35, src/project_routing.py:20, src/project_routing.py:34, A1/P3 | cao |
| DEP-009 | [SỰ THẬT] | ProjectRegistry import kiểu ManagedPrincipal từ module cùng chứa BearerAuthMiddleware. Cạnh chỉ xác nhận chia sẻ kiểu từ module auth. | src/project_registry.py:12, src/auth.py:14, src/auth.py:20, A1/P3 | cao |
| DEP-010 | [SỰ THẬT] | Preflight dùng kiểu ProjectWorkflow từ routing và bắt psycopg.Error trong use case khi làm việc với queue. | src/preflight.py:8, src/preflight.py:11, src/preflight.py:101, src/preflight.py:140, A1/P3 | cao |
| DEP-011 | [SỰ THẬT] | Factory HTTP Management biết Starlette, queue/setup, kết nối psycopg và cấu hình catalog/cache đọc từ môi trường. | src/management.py:7, src/management.py:13, src/management.py:18, src/management.py:85, src/management.py:93, src/management.py:104, src/management.py:252, A1/P3 | cao |
| DEP-012 | [SỰ THẬT] | Portal Activation phụ thuộc trực tiếp driver psycopg, ProjectBudget, isolated executor và Verifier. Nó vừa điều phối activation vừa mở kết nối và lắp Verifier. | src/portal_activation.py:16, src/portal_activation.py:17, src/portal_activation.py:21, src/portal_activation.py:204, src/portal_activation.py:289, src/portal_activation.py:360, A1/P3 | cao |
| DEP-013 | [SỰ THẬT] | ManagedRouter được inject vào build_app, WorkflowOperations là Protocol của routing, và DecisionProvider là Protocol cho chế độ reviewer/LLM. Đây là các điểm tách hiện có để kiểm tra khi chuyển lớp. | src/server.py:35, src/server.py:107, src/project_routing.py:20, src/project_routing.py:34, src/decision_provider.py:15, src/decision_provider.py:54, A1/P3 | cao |
| DEP-014 | [SỰ THẬT] | Reviewer Worker không import trực tiếp module Python nghiệp vụ trong cây tracked và giao tiếp qua MCP. Web Admin nằm ngoài đồ thị Python, gọi API qua fetch. | src/reviewer/reviewer_worker.py:23, src/reviewer/reviewer_worker.py:273, src/reviewer/reviewer_worker.py:278, web-admin/app/(admin)/admin-shell.jsx:17, A1/P4 | cao |
| DEP-015 | [SỰ THẬT] | pytest_report_plugin có degree bằng 0 trong AST production, nhưng pytest_diagnostics copy file plugin và dựng PYTHONPATH. Degree bằng 0 chưa đủ kết luận code chết. | src/pytest_diagnostics.py:52, src/pytest_diagnostics.py:57, src/verifier.py:26, A1/P4 | cao |
| DEP-016 | [NHẬN ĐỊNH] | managed_runtime có 11 cạnh đi trong production, server có 8. Fan-out ở điểm lắp ghép phù hợp vai trò hiện tại. Cần dùng các cạnh cụ thể ở DEP-005, DEP-008 và DEP-010 khi đánh giá chiều phụ thuộc, bên cạnh số fan-out. | src/managed_runtime.py:13, src/managed_runtime.py:22, src/managed_runtime.py:111, src/server.py:284, src/server.py:298, A1/P3 | cao |
| DEP-017 | [SỰ THẬT] | Import sâu quan sát được trong production như psycopg.types.json, cryptography.hazmat và mcp.client thuộc thư viện ngoài. Không thấy import trực tiếp từ production sang package tests. Truy cập thuộc tính riêng nội bộ quan sát được tập trung ở rules._HALT. | src/managed_report_storage.py:9, src/credential_vault.py:21, src/reviewer/reviewer_worker.py:23, src/managed_workflow.py:254, A1/P1/P3 | cao |
| DEP-018 | [NHẬN ĐỊNH] | Đồ thị AST cần được đọc cùng quyền sở hữu hợp đồng, transaction và lifecycle. Các cạnh MCP, callback và plugin cho thấy quan hệ runtime rộng hơn tập câu lệnh import. | src/reviewer/reviewer_worker.py:273, src/managed_workflow.py:16, src/setup_jobs.py:429, src/pytest_diagnostics.py:52, A1/P2/P4 | cao |

## Số liệu

| Nhóm import từ → đến | Số cạnh duy nhất |
|---|---:|
| src phẳng → src phẳng | 95 |
| src phẳng hoặc reviewer → tests | 0 |
| tests → src phẳng | 176 |
| tests → reviewer | 1 |
| tests → tests | 78 |
| tools → src phẳng | 2 |
| Tổng | 352 |

| Phạm vi | Cạnh xuất hiện trong scope | Số vị trí nguồn |
|---|---:|---:|
| Top-level trực tiếp | 281 | 298 |
| Top-level có if/try | 2 | 2 |
| Trong hàm | 75 | 120 |
| TYPE_CHECKING | 0 | 0 |

Một cạnh có thể xuất hiện ở nhiều scope. 420 là số bộ (module nguồn, module đích, scope, dòng), gom các alias trỏ về cùng module trên một câu import. 111 file gồm 41 src phẳng, 1 reviewer, 64 tests, 5 tools. Dùng cấu trúc vật lý làm nhóm vì ranh giới nghiệp vụ còn là nháp. Danh sách kề bên dưới có đủ hướng đi và vào cho từng module production hiện có.

## Lệnh đã chạy

**A1 — Đồ thị có thể tái lập.** PowerShell chọn Python của virtualenv từ Phase 0. Phân tích AST từ stdin, không import hay chạy ứng dụng.

~~~powershell
$p=(Get-ChildItem $env:TEMP -Directory -Filter supervisor-source-venv-* | Select-Object -First 1).FullName + '/Scripts/python.exe'
@'
import ast, collections as C, pathlib as P, subprocess, sys, tokenize
files = list(filter(None,subprocess.check_output(['git','ls-files','-z','*.py']).decode().split('\0')))
key=lambda p: p[4:-3].replace('/','.') if p.startswith('src/') else p[:-3].replace('/','.')
paths={key(p):p for p in files}
edges=C.defaultdict(set); occurrences=[]; foreign=C.defaultdict(set); private=[]; attrs=[]
for source,path in paths.items():
 with tokenize.open(path) as s: tree=ast.parse(s.read(),filename=path)
 parent={c:n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
 direct={}
 for n in ast.walk(tree):
  if not isinstance(n,(ast.Import,ast.ImportFrom)): continue
  ancestors=[]; x=parent.get(n)
  while x is not None: ancestors.append(x); x=parent.get(x)
  guards=[ast.unparse(a.test) for a in ancestors if isinstance(a,ast.If)]
  scope='typing' if any('TYPE_CHECKING' in g for g in guards) else ('local' if any(isinstance(a,(ast.FunctionDef,ast.AsyncFunctionDef)) for a in ancestors) else ('conditional' if any(isinstance(a,(ast.If,ast.Try)) for a in ancestors) else 'top'))
  pairs=[]
  for a in n.names:
   if isinstance(n,ast.Import): full=a.name; prefix=a.name
   elif n.level:
    bits=source.split('.')[:-n.level]
    if n.module: bits += n.module.split('.')
    prefix='.'.join(bits); full='.'.join(filter(None,[prefix,a.name]))
   else: prefix=n.module; full='.'.join((prefix,a.name))
   target=full if full in paths else prefix if prefix in paths else None
   if target and target != source:
    if isinstance(n,ast.Import): direct[a.asname or a.name.split('.')[0]]=target
    if isinstance(n,ast.ImportFrom) and a.name.startswith('_'): private.append((source,target,a.name,n.lineno))
    pairs.append(target)
   elif prefix.split('.')[0] not in sys.stdlib_module_names and prefix.split('.')[0] not in {'__future__','tests','reviewer','tools'}: foreign[prefix.split('.')[0]].add(source)
  for t in set(pairs): edges[(source,t)].add(scope); occurrences.append((source,t,scope,n.lineno))
 for n in ast.walk(tree):
  if isinstance(n,ast.Attribute) and n.attr.startswith('_') and isinstance(n.value,ast.Name) and n.value.id in direct: attrs.append((source,direct[n.value.id],n.attr,n.lineno))

b=lambda k: k.split('.')[0] if '.' in k else 'src-flat'
print('files',len(paths),C.Counter(map(b,paths)), 'edges',len(edges), 'occurrences',len(occurrences))
print('pairs',sorted(C.Counter((b(a),b(c)) for a,c in edges).items()))
for scope in ['top','conditional','local','typing']:
 print('scope',scope,len([e for e,ss in edges.items() if scope in ss]),sum(s==scope for _,_,s,_ in occurrences))
def groups(nodes,edges):
 outs={n:{c for a,c in edges if a==n and c in nodes} for n in nodes}
 def reach(n):
  seen={n}; todo=[n]
  while todo:
   found=outs[todo.pop()]-seen; seen.update(found); todo.extend(found)
  return seen
 rs={n:reach(n) for n in nodes}
 return sorted({tuple(sorted(c for c in rs[a] if a in rs[c])) for a in nodes if len([c for c in rs[a] if a in rs[c]])>1})
prod={a for a in paths if b(a) in ('src-flat','reviewer')}
for title,ee in [('all',edges), ('runtime', {e:ss for e,ss in edges.items() if ss-{'typing'}}),('top', {e:ss for e,ss in edges.items() if 'top' in ss}),('top+conditional', {e:ss for e,ss in edges.items() if ss&{'top','conditional'}})]:
 print(title,'SCC prod',groups(prod,ee),'all SCC',groups(set(paths),ee))
print('cycle evidence',[(a,c,s,l) for a,c,s,l in occurrences if any(a in g and c in g for g in groups(prod,edges))])
print('private-prod', [x for x in private if x[0] in prod])
print('private-prod-attrs', [x for x in attrs if x[0] in prod])
print('foreign-prod',sorted((k,sorted(v&prod)) for k,v in foreign.items() if v&prod))
for a in sorted(prod):
 print(f'{a}', 'out=',','.join(sorted(c for n,c in edges if n==a and c in prod)), 'in=',','.join(sorted(c for c,n in edges if n==a and c in prod)))
'@ | & $p -B -
~~~

Kết quả thô A1, gồm danh sách kề của 42 module production:

~~~text
files 111 Counter({'tests': 64, 'src-flat': 41, 'tools': 5, 'reviewer': 1}) edges 352 occurrences 420
pairs [(('src-flat', 'src-flat'), 95), (('tests', 'reviewer'), 1), (('tests', 'src-flat'), 176), (('tests', 'tests'), 78), (('tools', 'src-flat'), 2)]
scope top 281 298
scope conditional 2 2
scope local 75 120
scope typing 0 0
all SCC prod [('portal_activation', 'setup_jobs', 'setup_worker')] all SCC [('portal_activation', 'setup_jobs', 'setup_worker')]
runtime SCC prod [('portal_activation', 'setup_jobs', 'setup_worker')] all SCC [('portal_activation', 'setup_jobs', 'setup_worker')]
top SCC prod [] all SCC []
top+conditional SCC prod [('setup_jobs', 'setup_worker')] all SCC [('setup_jobs', 'setup_worker')]
cycle evidence [('portal_activation', 'setup_jobs', 'local', 194), ('setup_jobs', 'setup_worker', 'conditional', 496), ('setup_jobs', 'portal_activation', 'local', 429), ('setup_worker', 'setup_jobs', 'top', 19)]
private-prod []
private-prod-attrs [('engine', 'rules', '_HALT', 471), ('engine', 'rules', '_HALT', 264), ('engine', 'rules', '_HALT', 212), ('managed_report_storage', 'rules', '_HALT', 21), ('managed_workflow', 'rules', '_HALT', 254)]
foreign-prod [('cryptography', ['credential_vault', 'github_review']), ('dotenv', ['config']), ('httpx', ['decision_provider', 'github_review', 'llm', 'reviewer.reviewer_worker']), ('mcp', ['reviewer.reviewer_worker', 'server']), ('psycopg', ['accounts', 'credential_vault', 'managed_report_storage', 'management', 'portal_activation', 'preflight', 'preflight_queue', 'project_budget', 'project_registry', 'setup_jobs', 'setup_worker', 'sqlite_pg_rehearsal']), ('starlette', ['management', 'server']), ('uvicorn', ['server'])]
accounts out=  in= management
auth out=  in= project_registry,project_routing,server
command_args out=  in= config,managed_runtime,portal_activation,verifier
config out= command_args in= decision_provider,engine,llm,server
credential_vault out=  in= management,portal_activation,server,setup_jobs,setup_worker
decision_context out=  in= engine,llm,managed_workflow,portal_activation,storage
decision_provider out= config,llm in= engine
engine out= config,decision_context,decision_provider,llm,rules,storage,task_manifest,verifier in= server
environment_catalog out=  in= management,portal_activation,setup_jobs,setup_worker
git_branch out=  in= management,preflight
github_review out= project_registry,task_manifest in= managed_runtime
history out=  in= legacy_migration,storage
isolated_executor out=  in= managed_runtime,portal_activation,verifier
legacy_migration out= history,storage in= storage_admin
llm out= config,decision_context,rules,verifier in= decision_provider,engine
llm_metrics out= storage in= storage_admin
managed_report_storage out= project_budget,rules in= managed_runtime,managed_workflow
managed_runtime out= command_args,github_review,isolated_executor,managed_report_storage,managed_workflow,portal_activation,preflight,preflight_queue,project_registry,project_routing,task_manifest,verifier in= server
managed_workflow out= decision_context,managed_report_storage,project_routing,rules,task_manifest,verifier in= managed_runtime,portal_activation
management out= accounts,credential_vault,environment_catalog,git_branch,setup_jobs,setup_state in= server
portal_activation out= command_args,credential_vault,decision_context,environment_catalog,isolated_executor,managed_workflow,project_budget,rules,setup_jobs,setup_state,task_manifest,verifier in= managed_runtime,setup_jobs
preflight out= git_branch,project_routing,task_manifest in= managed_runtime
preflight_queue out=  in= managed_runtime
project_budget out=  in= managed_report_storage,portal_activation
project_registry out= auth in= github_review,managed_runtime,project_routing
project_routing out= auth,project_registry in= managed_runtime,managed_workflow,preflight
publication out=  in= storage_admin
pytest_diagnostics out=  in= verifier
pytest_report_plugin out=  in=
reviewer.reviewer_worker out=  in=
rules out= verifier in= engine,llm,managed_report_storage,managed_workflow,portal_activation,server
runtime_owner out= storage in= server
server out= auth,config,credential_vault,engine,managed_runtime,management,rules,runtime_owner in=
setup_jobs out= credential_vault,environment_catalog,portal_activation,setup_worker in= management,portal_activation,setup_worker
setup_state out=  in= management,portal_activation
setup_worker out= credential_vault,environment_catalog,setup_jobs in= setup_jobs
sqlite_pg_rehearsal out= storage in=
storage out= decision_context,history,task_manifest in= engine,legacy_migration,llm_metrics,runtime_owner,sqlite_pg_rehearsal,storage_admin
storage_admin out= legacy_migration,llm_metrics,publication,storage,task_manifest in=
task_manifest out=  in= engine,github_review,managed_runtime,managed_workflow,portal_activation,preflight,storage,storage_admin,verifier
verifier out= command_args,isolated_executor,pytest_diagnostics,task_manifest,windows_job in= engine,llm,managed_runtime,managed_workflow,portal_activation,rules
windows_job out=  in= verifier
~~~

- **P1** — Get-Content docs/audit/parts/00-recon.md, git ls-files '*.py' và Get-Command python,py. Kiểm cây tracked và môi trường.
- **P2** — rg -n 'setup_jobs|ManagedWorkflow|def activate|def execute' src/portal_activation.py src/setup_jobs.py src/setup_worker.py. Đọc thêm context dòng 429 và 495 của Setup Jobs, thấy import trong step 6 và nhánh __main__.
- **P3** — rg -n '^(from |import |class |def |async def )|os\.environ|importlib\.' src/managed_workflow.py src/portal_activation.py src/setup_jobs.py src/setup_worker.py src/rules.py src/management.py src/preflight.py src/decision_provider.py src/project_routing.py src/project_registry.py src/llm.py src/verifier.py. Các dòng đầu ra gồm src/rules.py:20 from verifier import VerifyResult, src/managed_workflow.py:16 from managed_report_storage import ManagedReportClaim, ManagedReportStorage và src/project_routing.py:20 class WorkflowOperations(Protocol).
- **P4** — rg -n 'api/admin|fetch\(' web-admin -g '*.jsx', rg -n 'client|list_pending_decisions|submit_review' src/reviewer/reviewer_worker.py, rg -n 'pytest_report_plugin|PYTEST_PLUGINS' src/pytest_diagnostics.py. Đầu ra gồm web-admin/app/(admin)/admin-shell.jsx:17 fetch('/api/admin/' + path) và src/reviewer/reviewer_worker.py:278 call_tool("list_pending_decisions").

## Điều KHÔNG XÁC ĐỊNH / câu hỏi cần con người

- KHÔNG XÁC ĐỊNH import động ngoài câu import/from, hợp đồng qua JSON/SQL, hoặc cạnh nào thực sự đi qua trên mọi mode nền tảng từ số liệu AST. Alias tracking thuộc tính riêng chỉ theo import module [as alias]. Phép đo không theo alias giá trị hay attribute của object.
- Chuẩn hóa tên module theo import root src. Import trong thân class được xem là top nếu không có guard/hàm. Thuật toán không đánh giá giá trị của if, nên nhánh CLI vẫn hiện trong đồ thị tổng. Với namespace package, đếm file cụ thể và không cấp node riêng cho package ảo.
- KHÔNG XÁC ĐỊNH những kiểu nào là API ổn định cho caller ngoài repository. PO cần xác nhận quyền sở hữu hợp đồng chung của hard rules và mức độc lập giữa Setup, Activation, Managed Execution.
- Chưa chạy import để đo thứ tự runtime, chưa chạy tests/build, chưa sửa source/config/test. Thời lượng audit và viết khoảng 5 phút.

## Phụ lục đối chiếu ngữ cảnh ứng viên

Sau khi vai Domain Mapper xuất bảng tại docs/audit/parts/01-domain.md:83, đối chiếu import theo các nhóm nháp. Mỗi module được gán duy nhất một nhóm chỉ để đếm, không xác nhận context ownership. Group Worker là tiến trình MCP ngoài đồ thị use case. Composition/shared giữ các module lắp ghép/hỗ trợ chưa gán. Mỗi số là số cặp file nguồn–đích duy nhất, bỏ cạnh nội nhóm.

| Nhóm | Phụ thuộc ra | Phụ thuộc vào |
|---|---|---|
| Composition/shared | GitReview (1), Identity (3), Legacy (2), Managed (3), Setup (4), Verify (5) | Legacy (3), Managed (1), Setup (2), Verify (3) |
| DataOps | Legacy (5), Verify (1) | — |
| GitReview | Setup (1), Verify (1) | Composition/shared (1) |
| Identity | — | Composition/shared (3), Setup (6) |
| Legacy | Composition/shared (3), Managed (5), Verify (4) | Composition/shared (2), DataOps (5) |
| Managed | Composition/shared (1), Verify (3) | Composition/shared (3), Legacy (5), Setup (4) |
| Setup | Composition/shared (2), Identity (6), Managed (4), Verify (3) | Composition/shared (4), GitReview (1) |
| Verify | Composition/shared (3) | Composition/shared (5), DataOps (1), GitReview (1), Legacy (4), Managed (3), Setup (3) |
| Worker | — | — |

60/95 cạnh đi qua nhóm nháp; 35 nằm nội nhóm. Setup có cạnh đến cả Identity, Managed và Verify. Legacy phụ thuộc các module rule/evidence dùng chung; bảng không hàm ý Legacy gọi Managed runtime qua IPC. GitReview có cạnh đến ProjectRegistry và task_manifest, phù hợp giả thiết adapter có quan hệ với cả đăng ký project và evidence, chưa đủ để khẳng định context độc lập.

**DEP-019 [NHẬN ĐỊNH], tự tin vừa.** Tập module ứng viên chuyển được thành đồ thị tĩnh, nhưng một số file còn kiêm nhiều vai. Quyền sở hữu rules/decision context và verify evidence ảnh hưởng nhiều đến tỷ lệ liên ngữ cảnh, nên dùng con số để kiểm câu hỏi ownership. Bằng chứng đường biên gồm src/rules.py:20, src/managed_workflow.py:14, src/portal_activation.py:371, src/github_review.py:18 và DOM tại docs/audit/parts/01-domain.md:83.

Dùng nội dung dưới đây nối vào cuối script Python A1, trước dòng kết thúc here-string PowerShell. Kết quả thô là bảng 9 nhóm ở trên và dòng cross_edges 60.

~~~python

groupings={
'Identity': 'accounts auth credential_vault',
'Setup': 'management project_registry setup_state setup_jobs portal_activation environment_catalog setup_worker',
'Managed': 'managed_workflow managed_report_storage rules project_budget decision_context',
'Verify': 'verifier task_manifest preflight preflight_queue isolated_executor pytest_diagnostics pytest_report_plugin windows_job',
'GitReview': 'github_review',
'Legacy': 'engine storage history llm decision_provider',
'DataOps': 'storage_admin legacy_migration sqlite_pg_rehearsal publication llm_metrics'}
name={n:g for g,ns in groupings.items() for n in ns.split()}
name['reviewer.reviewer_worker']='Worker'
group=lambda n: name.get(n,'Composition/shared')
rows=C.Counter((group(a),group(c)) for a,c in edges if a in prod and c in prod and group(a)!=group(c))
for g in sorted(set(name.values())|{'Composition/shared'}):
 def fmt(p): return ', '.join(f'{k} ({n})' for k,n in sorted(p)) or '—'
 print(f'| {g} | {fmt((c,n) for (a,c),n in rows.items() if a==g)} | {fmt((a,n) for (a,c),n in rows.items() if c==g)} |')
print('cross_edges',sum(rows.values()))
~~~
