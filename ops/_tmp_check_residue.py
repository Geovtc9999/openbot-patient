
import subprocess, json
names = subprocess.check_output(['docker', 'ps', '--format', '{{.Names}}']).decode().splitlines()
db = [n for n in names if n.startswith('db-p2adpgwruqihljyim9qpcsgm')][0]
env_json = json.loads(subprocess.check_output(['docker', 'inspect', db, '--format', '{{json .Config.Env}}']).decode())
pw = [e.split('=', 1)[1] for e in env_json if e.startswith('MYSQL_ROOT_PASSWORD=')][0]
sql = "SELECT COUNT(*) FROM `user` WHERE name LIKE '%dr.test.interface%' OR runtime_name LIKE '%dr.test.interface%';"
r = subprocess.run(['docker', 'exec', '-i', db, 'mysql', '-uroot', '-p' + pw, '-N', '-B', 'casibase'], input=sql.encode(), capture_output=True)
print('USER_TABLE_TEST_RESIDUE_COUNT=' + r.stdout.decode().strip())
