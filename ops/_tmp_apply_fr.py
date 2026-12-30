import json
import subprocess

OA = 'openagent-3d8xdgl6naafli0jgpjhzgfn'
MAIN_REL = 'static/js/main.dd5f5c17.js'

fr_nested = json.loads(subprocess.check_output(['curl', '-fsSL', 'https://raw.githubusercontent.com/Geovtc9999/openbot-patient/50057c087e63858429f636ed201df33d63ee8b54/ops/_tmp_fr_data.json'], timeout=60).decode('utf-8'))
assert len(fr_nested) == 30, f'unexpected namespaces: {len(fr_nested)}'

subprocess.run(['docker', 'cp', f'{OA}:/web/build/{MAIN_REL}', '/tmp/main.orig.js'], check=True)
t = open('/tmp/main.orig.js', encoding='utf-8').read()

lng_orig = 'lng:function(){var e=localStorage.getItem("language");if(void 0===e||null===e)switch(navigator.language){case"en":case"en-US":default:e="en";break;case"zh-CN":case"zh":e="zh"}return Hdn.includes(e)||(e="en"),e}()'
res_anchor = 'zh:Gdn},Hdn=["en","zh"]'

assert t.count(lng_orig) == 1, f'lng_orig count={t.count(lng_orig)}'
assert t.count(res_anchor) == 1, f'res_anchor count={t.count(res_anchor)}'

fr_json_text = json.dumps(fr_nested, ensure_ascii=False, separators=(',', ':'))
js_str_lit = json.dumps(fr_json_text, ensure_ascii=False).replace(' ', '\\u2028').replace(' ', '\\u2029')

t_new = t.replace(res_anchor, f'zh:Gdn,fr:JSON.parse({js_str_lit})}},Hdn=["en","zh","fr"]')
t_new = t_new.replace(lng_orig, 'lng:function(){var e=localStorage.getItem("language");return Hdn.includes(e)?e:"fr"}()')

assert t_new != t
assert 'Hdn=["en","zh","fr"]' in t_new
assert 'Nouvelle conversation' in t_new
open('/tmp/main.fr.js', 'w', encoding='utf-8').write(t_new)

subprocess.run(['docker', 'exec', OA, 'mkdir', '-p', '/files/openagent/custom'], check=True)
subprocess.run(['docker', 'cp', '/tmp/main.orig.js', f'{OA}:/files/openagent/custom/main.original.js'], check=True)
subprocess.run(['docker', 'cp', '/tmp/main.fr.js', f'{OA}:/files/openagent/custom/main.fr.js'], check=True)
subprocess.run(['docker', 'cp', '/tmp/main.fr.js', f'{OA}:/web/build/{MAIN_REL}'], check=True)
subprocess.run(['docker', 'exec', OA, 'chmod', '644', '/files/openagent/custom/main.fr.js', '/files/openagent/custom/main.original.js', f'/web/build/{MAIN_REL}'], check=True)

print('FR_PATCH_SERVER_OK orig_bytes=', len(t.encode('utf-8')), 'new_bytes=', len(t_new.encode('utf-8')))
