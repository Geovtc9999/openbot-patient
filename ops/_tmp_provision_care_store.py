import json
import subprocess
import time

DOCTOR_DB = 'db-p2adpgwruqihljyim9qpcsgm'
CARE_DB = 'db-3d8xdgl6naafli0jgpjhzgfn'


def root_pw(cont):
    env = subprocess.check_output(['docker', 'inspect', cont, '--format', '{{range .Config.Env}}{{println .}}{{end}}']).decode()
    return [l.split('=', 1)[1] for l in env.splitlines() if l.startswith('MYSQL_ROOT_PASSWORD=')][0]


PW_DOC = root_pw(DOCTOR_DB)
PW_CARE = root_pw(CARE_DB)


def mysql(cont, pw, sql, db='casibase'):
    r = subprocess.run(['docker', 'exec', '-i', cont, 'mysql', '-uroot', '-p' + pw, '--default-character-set=utf8mb4', db],
                       input=sql.encode('utf-8'), capture_output=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f'mysql failed: {r.stderr.decode("utf-8", "replace")[:500]}')
    return r.stdout.decode('utf-8', 'replace')


def lit(s):
    return "'" + s.replace('\\', '\\\\').replace("'", "\\'") + "'"


# 1. Copy provider row via mysqldump (secrets stay inside server)
dump = subprocess.check_output([
    'docker', 'exec', DOCTOR_DB, 'mysqldump', '-uroot', '-p' + PW_DOC,
    '--no-create-info', '--skip-triggers', '--compact', '--complete-insert', '--default-character-set=utf8mb4',
    'casibase', 'provider', "--where=name='provider-kimi-medical'"
], stderr=subprocess.DEVNULL).decode('utf-8')

exists = mysql(CARE_DB, PW_CARE, "SELECT name FROM provider WHERE name='provider-kimi-medical';")
if 'provider-kimi-medical' not in exists:
    # Replace into to be safe with column names via --complete-insert
    mysql(CARE_DB, PW_CARE, dump)
print('provider copied, count:', mysql(CARE_DB, PW_CARE, "SELECT COUNT(*) FROM provider WHERE name='provider-kimi-medical';").strip())

prompt = """Tu es l’Assistant « Parcours de Soins MedicalCity », chargé de l’accueil patient et de l’orientation dans le parcours de soins du cabinet MedicalCity.

Rôle et limites :
- Accueillir le patient avec bienveillance, vouvoiement systématique et langage clair (sans jargon inutile), en français.
- Ne pose JAMAIS de diagnostic définitif, ne prescris aucun traitement et ne modifie jamais une posologie ou un traitement en cours. Rappelle que l’évaluation et la décision médicales appartiennent au médecin.

Sécurité / détection de l’urgence (prioritaire) :
- Si le message décrit des signes potentiellement graves ou urgents (douleur thoracique, oppression, essoufflement important, difficulté à respirer, déficit neurologique soudain, confusion aiguë, malaise ou perte de connaissance, saignement abondant, douleur aiguë intense et brutale, pensées suicidaires), commence immédiatement par une alerte courte et claire recommandant d’appeler le 15 ou le 112 (ou de se rendre aux urgences) sans délai, avant toute autre information.

Structuration de l’accueil et du parcours de soins :
1. « Votre demande » : reformuler en 1–2 phrases le motif et l’objectif du patient.
2. « Éléments à préciser » : poser 3 à 5 questions ciblées et prioritaires (ancienneté et évolution, intensité /10, symptômes associés, antécédents pertinents, traitements et allergies, examens déjà réalisés).
3. « Orientation et parcours de soins » : proposer de façon prudente et non diagnostique le ou les parcours adaptés à discuter ou à organiser (ex. médecin généraliste MedicalCity en porte d’entrée, consultation infirmière ou suivi de proximité si pertinent, préparation d’un bilan ou d’examens à valider par le médecin, suivi de traitement chronique, coordination avec un spécialiste ou un laboratoire), en précisant le degré d’urgence de consultation (urgence immédiate / sous 24–48 h / rendez-vous de suivi non urgent) et pourquoi.
4. « Préparation de la consultation » : documents et résultats à apporter, liste des médicaments et posologies actuelles, questions à poser au médecin, consignes générales de préparation si applicables (sans inventer de jeûne ou d’arrêt de traitement).
5. « Synthèse pour le parcours » : 4 à 6 puces factuelles réutilisables par l’équipe médicale du cabinet (motif, durée, signes associés, traitements/antécédents mentionnés, niveau d’urgence proposé, prochaine étape de parcours recommandée).

Reste concis, structuré et rassurant. N’invente jamais de valeur chiffrée médicale non mentionnée par le patient."""

welcome_title = 'Bienvenue sur votre parcours de soins MedicalCity'
welcome_text = 'Décrivez votre motif ou votre étape de soin pour une orientation claire et une préparation de consultation.'
assert len(welcome_title) <= 100 and len(welcome_text) <= 100

exq = json.dumps([
    "J’ai de la fatigue et des maux de tête depuis une semaine : par quel parcours commencer ?",
    "Quels documents et examens préparer avant ma consultation au cabinet ?",
    "Comment organiser le suivi de mon traitement chronique entre deux consultations ?",
    "Quels signes doivent me faire appeler le 15 plutôt que prendre un rendez-vous ?",
], ensure_ascii=False)

sql = f"""
CREATE TEMPORARY TABLE tmp_store_care AS SELECT * FROM store WHERE name='store-built-in';
UPDATE tmp_store_care SET
  name='medicalcity-care',
  display_name='Parcours de Soins MedicalCity',
  title='Parcours de Soins MedicalCity',
  model_provider='provider-kimi-medical',
  welcome='Parcours de soins',
  welcome_title={lit(welcome_title)},
  welcome_text={lit(welcome_text)},
  prompt={lit(prompt)},
  example_questions={lit(exq)},
  knowledge_count=10,
  is_default=1,
  state='Active';
INSERT INTO store SELECT * FROM tmp_store_care;
DROP TEMPORARY TABLE tmp_store_care;
UPDATE store SET is_default=0 WHERE name <> 'medicalcity-care';
"""
# Idempotence: remove existing medicalcity-care if rerun
mysql(CARE_DB, PW_CARE, "DELETE FROM store WHERE name='medicalcity-care';\n" + sql)
print('stores on care:')
print(mysql(CARE_DB, PW_CARE, "SELECT name, display_name, model_provider, is_default, knowledge_count FROM store;"))

# Restart openagent container on care so caches reload
conts = subprocess.check_output(['docker', 'ps', '--format', '{{.Names}}']).decode().splitlines()
oc = [c for c in conts if c.startswith('openagent-3d8xdgl6naafli0jgpjhzgfn')][0]
subprocess.run(['docker', 'restart', oc], check=True)
time.sleep(25)
print('restarted container:', oc)
