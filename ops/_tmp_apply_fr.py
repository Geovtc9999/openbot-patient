import json
import subprocess
import urllib.request

OA = 'openagent-3d8xdgl6naafli0jgpjhzgfn'
NEW_NAME = 'main.f20000dd5f5c17.js'

fr_nested = json.loads(urllib.request.urlopen('https://raw.githubusercontent.com/Geovtc9999/openbot-patient/5851ae8556e476ea40c4810bfd82d929ef277015/ops/_tmp_fr_data.json', timeout=60).read().decode('utf-8'))
assert len(fr_nested) == 30

subprocess.run(['docker', 'exec', OA, 'cp', '/files/openagent/custom/main.original.js', '/web/build/static/js/main.dd5f5c17.js'], check=True)
subprocess.run(['docker', 'cp', f'{OA}:/files/openagent/custom/main.original.js', '/tmp/main.orig.js'], check=True)
t = open('/tmp/main.orig.js', encoding='utf-8').read()

lng_orig = 'lng:function(){var e=localStorage.getItem("language");if(void 0===e||null===e)switch(navigator.language){case"en":case"en-US":default:e="en";break;case"zh-CN":case"zh":e="zh"}return Hdn.includes(e)||(e="en"),e}()'
setlang_orig = 'setLanguage",value:function(e){var t=localStorage.getItem("language");""!==t&&t!==_n.language&&Ui(t)}'
res_anchor = 'zh:Gdn},Hdn=["en","zh"]'

for label, a in [('lng', lng_orig), ('setlang', setlang_orig), ('res', res_anchor)]:
    c = t.count(a)
    print(label, 'count:', c)
    assert c == 1, f'{label} count={c}'

fr_json_text = json.dumps(fr_nested, ensure_ascii=False, separators=(',', ':'))
js_str_lit = json.dumps(fr_json_text, ensure_ascii=False)
js_str_lit = js_str_lit.replace(chr(0x2028), '\\u2028').replace(chr(0x2029), '\\u2029')

t_new = t.replace(res_anchor, f'zh:Gdn,fr:JSON.parse({js_str_lit})}},Hdn=["en","zh","fr"]')
t_new = t_new.replace(lng_orig, 'lng:function(){var e=localStorage.getItem("language");return Hdn.includes(e)?e:"fr"}()')
t_new = t_new.replace(setlang_orig, 'setLanguage",value:function(e){var t=localStorage.getItem("language");("en"===t||"zh"===t||"fr"===t)&&t!==_n.language&&Ui(t)}')

assert 'Hdn=["en","zh","fr"]' in t_new
assert 'Nouvelle conversation' in t_new
assert ('"fr"===t') in t_new

open('/tmp/' + NEW_NAME, 'w', encoding='utf-8').write(t_new)
subprocess.run(['docker', 'cp', '/tmp/' + NEW_NAME, f'{OA}:/files/openagent/custom/' + NEW_NAME], check=True)
subprocess.run(['docker', 'cp', '/tmp/' + NEW_NAME, f'{OA}:/web/build/static/js/' + NEW_NAME], check=True)
subprocess.run(['docker', 'exec', OA, 'rm', '-f', '/files/openagent/custom/main.fr.js', '/web/build/static/js/main.fr.js'], check=True)
subprocess.run(['docker', 'exec', OA, 'chmod', '644', f'/files/openagent/custom/{NEW_NAME}', f'/web/build/static/js/{NEW_NAME}', '/web/build/static/js/main.dd5f5c17.js'], check=True)

subprocess.run(['docker', 'cp', f'{OA}:/files/openagent/custom/index.html', '/tmp/cindex.html'], check=True)
idx = open('/tmp/cindex.html', encoding='utf-8').read()
assert '/static/js/main.dd5f5c17.js' in idx
idx2 = idx.replace('/static/js/main.dd5f5c17.js', '/static/js/' + NEW_NAME)
open('/tmp/cindex_new.html', 'w', encoding='utf-8').write(idx2)
subprocess.run(['docker', 'cp', '/tmp/cindex_new.html', f'{OA}:/files/openagent/custom/index.html'], check=True)
subprocess.run(['docker', 'cp', '/tmp/cindex_new.html', f'{OA}:/web/build/index.html'], check=True)
subprocess.run(['docker', 'exec', OA, 'chmod', '644', '/files/openagent/custom/index.html', '/web/build/index.html'], check=True)

print('NEW_BUNDLE_PATCH_OK', NEW_NAME)
