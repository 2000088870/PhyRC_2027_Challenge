"""Ca thu cho guard.py: python3 .claude/hooks/test_guard.py (khong can Isaac Sim)."""
import json, os, subprocess
ROOT=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
G=ROOT+'/.claude/hooks/guard.py'
def run(tool, **ti):
    r=subprocess.run(['python3',G],input=json.dumps({'tool_name':tool,'tool_input':ti}),capture_output=True,text=True,check=False,env={**os.environ,'CLAUDE_PROJECT_DIR':ROOT},cwd=ROOT)
    return r.returncode
cases=[
 ('Edit',dict(file_path=ROOT+'/src/PhyRC_Sim/Policy/evaluation.py'),2),
 ('Write',dict(file_path=ROOT+'/src/PhyRC_Sim/Env_Config/Randomization.py'),2),
 ('Edit',dict(file_path=ROOT+'/config/policy_interface.json'),2),
 ('Write',dict(file_path='docs/competition/RULES.md'),2),
 ('Edit',dict(file_path=ROOT+'/participant/step3_v16/../../config/geometry.json'),2),
 ('Edit',dict(file_path=ROOT+'/participant/step3_v16/step3_shell.py'),0),
 ('Write',dict(file_path=ROOT+'/README_NHAT_KY.md'),0),
 ('Write',dict(file_path=ROOT+'/docs/videos/x.md'),0),
 ('Bash',dict(command='git push --force origin main'),2),
 ('Bash',dict(command='git push -f origin x'),2),
 ('Bash',dict(command='git push --force-with-lease'),2),
 ('Bash',dict(command='git reset --hard HEAD~1'),2),
 ('Bash',dict(command='git add .'),2),
 ('Bash',dict(command='git add -A && git commit -m x'),2),
 ('Bash',dict(command='git add README.md AGENTS.md'),0),
 ('Bash',dict(command='git push -u origin claude/project-thread-f3x7lr'),0),
 ('Bash',dict(command="sed -i 's/a/b/' src/PhyRC_Sim/Policy/stages.py"),2),
 ('Bash',dict(command='echo x > config/geometry.json'),2),
 ('Bash',dict(command='rm -rf docs/competition'),2),
 ('Bash',dict(command='cp participant/a.py src/PhyRC_Sim/Policy/'),2),
 ('Bash',dict(command='cp src/PhyRC_Sim/Policy/stages.py participant/research/RESEARCH_ONLY_stages.py'),0),
 ('Bash',dict(command='cat src/PhyRC_Sim/Policy/stages.py > /tmp/x.py 2>&1'),0),
 ('Bash',dict(command='grep -rn foo src/PhyRC_Sim config docs/competition'),0),
 ('Bash',dict(command='git config user.name x && rm /tmp/a'),0),
 ('Bash',dict(command='git checkout -b new'),0),
 ('Bash',dict(command='git checkout -- src/PhyRC_Sim/Policy/stages.py'),2),
 ('Read',dict(file_path=ROOT+'/config/geometry.json'),0),
]
fail=0
for t,ti,exp in cases:
    got=run(t,**ti)
    ok=got==exp; fail+= not ok
    print('OK ' if ok else 'FAIL', t, ti, 'exp',exp,'got',got)
print(f'{len(cases)-fail}/{len(cases)} dat'); raise SystemExit(1 if fail else 0)
