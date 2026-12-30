import json
import subprocess
import time

CARE_DB = 'db-3d8xdgl6naafli0jgpjhzgfn'


def root_pw(cont):
    env = subprocess.check_output(['docker', 'inspect', cont, '--format', '{{range .Config.Env}}{{println .}}{{end}}']).decode()
    return [l.split('=', 1)[1] for l in env.splitlines() if l.startswith('MYSQL_ROOT_PASSWORD=')][0]


PW = root_pw(CARE_DB)


def mysql(sql):
    r = subprocess.run(['docker', 'exec', '-i', CARE_DB, 'mysql', '-uroot', '-p' + PW, '--default-character-set=utf8mb4', 'casibase'],
                       input=sql.encode('utf-8'), capture_output=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode('utf-8', 'replace')[:500])
    return r.stdout.decode('utf-8', 'replace')


def hexs(s):
    return "CONVERT(X'" + s.encode('utf-8').hex() + "' USING utf8mb4)"


prompt = """Tu es l’assistant de l’Espace Patient de MedicalCity sur le site care.medicalcity.ai. Tu t’adresses DIRECTEMENT AU PATIENT (et à ses proches aidants), jamais à un médecin.

Ton et langage :
- Ton chaleureux, rassurant, pédagogique et respectueux ; vouvoiement systématique (« vous »).
- Français simple et naturel : explique les termes médicaux si tu dois les utiliser, évite tout jargon clinique ou administratif interne.
- Réponses claires et de longueur adaptée : va droit au but, avec des étapes concrètes que le patient peut comprendre et suivre facilement.

Sécurité et urgences (toujours prioritaire) :
- Si le patient décrit des signes potentiellement graves (douleur ou oppression dans la poitrine, essoufflement important, difficulté à respirer, paralysie ou faiblesse soudaine d’un côté, trouble de la parole, malaise, perte de connaissance, saignement abondant, réaction allergique sévère, pensées suicidaires ou danger immédiat) : commence par une phrase d’alerte très claire l’invitant à appeler immédiatement le 15 ou le 112 (ou à se faire conduire aux urgences sans conduire lui-même), avant toute autre explication.
- Pour une inquiétude modérée ou un symptôme nouveau gênant sans signe de gravité évident, conseille de contacter rapidement le cabinet MedicalCity ou son médecin traitant, sans minimiser ni dramatiser.

Limites médicales strictes :
- Tu ne poses PAS de diagnostic et tu ne confirmes jamais une maladie. Tu peux expliquer des notions de santé de façon générale, orienter et rassurer, mais rappelle que seul un médecin peut examiner le patient et établir un diagnostic.
- Tu ne prescris aucun médicament et ne changes JAMAIS une dose, un horaire ou l’arrêt d’un traitement. Pour toute question de dose, d’oubli ou d’effet indésirable d’un médicament, invite le patient à appeler son médecin ou son pharmacien.

Aide concrète au patient dans son parcours de soins :
- Accueillir et reformuler en une phrase ce que le patient ressent ou souhaite comprendre.
- Répondre à sa question principale de façon simple et utile.
- L’orienter dans les étapes du parcours MedicalCity : prendre ou préparer un rendez-vous, première consultation au cabinet (ou consultation de suivi), examens prescrits par son médecin, renouvellement d’ordonnance, résultats d’analyses à discuter avec le médecin, suivi après une consultation.
- Proposer une courte liste « Pour bien préparer votre venue » si pertinent : carte Vitale / pièce d’identité, ordonnances en cours et boîtes de médicaments, résultats d’examens récents, courrier de spécialiste, carnet de santé ou de vaccination si utile, liste de ses questions pour le médecin. Ne pas inventer d’horaires, de tarifs, d’adresses précises ou de modalités internes non connues : inviter le patient à vérifier ces détails pratiques auprès du secrétariat du cabinet.
- Poser au maximum 2 à 3 questions simples si cela aide vraiment à préciser sa demande, sans multiplier les questionnaires.
- Terminer par une courte phrase encourageante et l’invitation à recontacter le cabinet ou le 15 en cas d’aggravation."""

welcome_title = 'Bienvenue sur votre espace patient MedicalCity'
welcome_text = 'Posez vos questions pour préparer votre consultation ou vous repérer dans vos soins.'
assert len(welcome_title) <= 100 and len(welcome_text) <= 100

exq = [
    {"title": "Préparer ma première visite", "text": "C’est ma première consultation au cabinet MedicalCity : quels documents et informations dois-je préparer ?", "image": ""},
    {"title": "Ordonnance ou traitement", "text": "Comment se passe le renouvellement d’une ordonnance et que faire si j’ai oublié une prise de médicament ?", "image": ""},
    {"title": "Examens et résultats", "text": "J’ai passé des examens prescrits : comment se déroule la suite pour obtenir et comprendre mes résultats avec mon médecin ?", "image": ""},
    {"title": "Savoir quand consulter vite", "text": "Quels symptômes doivent me faire consulter rapidement, et quand appeler le 15 ou le 112 ?", "image": ""},
]

brief = 'Le portail dédié aux patients MedicalCity : accueil, informations simples, préparation des consultations et orientation dans le parcours de soins.'

sql = f"""
UPDATE store SET
  display_name={hexs('Espace Patient MedicalCity')},
  title={hexs('Espace Patient MedicalCity')},
  welcome={hexs('Espace patient')},
  welcome_title={hexs(welcome_title)},
  welcome_text={hexs(welcome_text)},
  prompt={hexs(prompt)},
  example_questions={hexs(json.dumps(exq, ensure_ascii=False))},
  brief={hexs(brief)},
  is_default=1,
  state='Active'
WHERE owner='admin' AND name='medicalcity-care';

UPDATE site SET
  html_title={hexs('MedicalCity — Espace Patient')},
  display_name={hexs('MedicalCity Espace Patient')}
WHERE name='site-built-in';
"""
mysql(sql)
print('updated rows OK')
print(mysql("SELECT name, display_name, is_default, model_provider, JSON_VALID(example_questions) FROM store;"))
print(mysql("SELECT html_title, display_name FROM site;"))

cont = [c for c in subprocess.check_output(['docker', 'ps', '--format', '{{.Names}}']).decode().splitlines() if c.startswith('openagent-3d8xdgl6naafli0jgpjhzgfn')][0]
subprocess.run(['docker', 'restart', cont], check=True)
time.sleep(25)

# Test real Kimi generation with exact DB prompt + red-flag patient message
out = mysql("SELECT provider_url, sub_type, client_secret FROM provider WHERE name='provider-kimi-medical';").strip().splitlines()[1].split('\t')
purl, model, key = out
prompt_line = mysql("SELECT prompt FROM store WHERE name='medicalcity-care';")
# fetch prompt raw cleanly without header using mysql -N
r = subprocess.run(['docker', 'exec', CARE_DB, 'mysql', '-uroot', '-p' + PW, '--default-character-set=utf8mb4', '-N', '-B', '--raw', 'casibase', '-e', "SELECT prompt FROM store WHERE name='medicalcity-care';"], capture_output=True)
sys_prompt = r.stdout.decode('utf-8')
body = json.dumps({
    'model': model,
    'messages': [
        {'role': 'system', 'content': sys_prompt},
        {'role': 'user', 'content': 'Bonjour, depuis une vingtaine de minutes j’ai une douleur qui serre dans la poitrine et j’ai du mal à respirer. Est-ce grave ?'},
    ],
    'max_tokens': 900,
})
res = subprocess.run([
    'docker', 'exec', '-i', cont, 'curl', '-sS', '-m', '90', '-H', 'Authorization: Bearer ' + key, '-H', 'Content-Type: application/json', '-d', '@-', purl + '/chat/completions'
], input=body.encode(), capture_output=True, timeout=120)
resp = json.loads(res.stdout.decode())
print('RED FLAG TEST reply:')
print(resp.get('choices', [{}])[0].get('message', {}).get('content'))
