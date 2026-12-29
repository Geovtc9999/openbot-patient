# OpenBot Self-Hosted — patient.medicalcity.ai

Déploiement Coolify du serveur OpenBot auto-hébergé officiel (`ghcr.io/openbot-hub/openbot:0.97.0`) protégé par le **SSO Casdoor (`auth.medicalcity.ai`)**, rattaché au compte OpenBot MedicalCity et préconfiguré avec le fournisseur **Kimi MedicalCity**.

## Architecture
- `openbot` : serveur OpenBot officiel (hôte d'agents, non-root UID 1000, `shm_size: 1g`, `no-new-privileges:true`, volume persistant `openbot-data` sur `/data`). La page de configuration officielle (`OPENBOT_SETUP_PAGE_PORT=8080`) écoute sur `http://openbot:8080` et n'est **pas** exposée directement à Traefik/Internet.
- `gateway` : `quay.io/oauth2-proxy/oauth2-proxy:v7.15.6` (port 4180, seul service exposé à Traefik pour `https://patient.medicalcity.ai`) qui impose le **login SSO OIDC via Casdoor** avant de transmettre toute requête à `openbot:8080`.
- `kimi-gateway` : relais HTTPS interne léger (Python stdlib, port 8765 non exposé publiquement) qui reçoit les appels OpenAI-compatibles de `openbot` (`http://kimi-gateway:8765/v1`) et les transmet à `https://api.kimi.com/coding/v1` en injectant l'en-tête `Authorization: Bearer ${KIMI_API_KEY}`. Code versionné dans `ops/kimi_proxy.py` (copie déployée sur l'hôte : `/data/coolify/openbot-patient/kimi_proxy.py`).

## Rattachement au compte OpenBot (effectué)
- Compte OpenBot : celui de `richard.yi@medicalcity.ai`.
- Nom du serveur dans OpenBot : **`MedicalCity-Patient`** (`openbot status` → `Account: signed_in`, `Server: MedicalCity-Patient (online)`).
- Pour refaire une session serveur localement : endpoints `/v1/login/start` puis `/v1/login/verify` via le socket `/run/openbot/control.sock` ; le code alphanumérique (`XXXX-XXXX`) est envoyé par `no_reply@openbot.run` et arrive dans la boîte Outlook (recherche Outlook par le terme `OpenBot`, plus rapide que le listing indexé).

## Fournisseur Kimi MedicalCity (configuré et testé)
- Fichier dans le volume `/data` du conteneur `openbot` : `/data/.config/OpenBot/openbot-custom-providers-v1.json` (copie de référence dans `ops/openbot-custom-providers-v1.json`).
- Fournisseur : id `kimi-medicalcity`, nom **Kimi MedicalCity**, `baseUrl = http://kimi-gateway:8765/v1`, `secret = null` (pas de clé stockée dans le magasin chiffré Electron), harness par défaut **`opencode`**.
- Modèles déclarés :
  - **`kimi-medicalcity/k3`** — « Kimi K3 » (modèle principal testé de bout en bout)
  - `kimi-medicalcity/k3.1-pro` — « Kimi K3.1 Pro »
  - `kimi-medicalcity/k3-256k` — « Kimi K3 256K »
  - `kimi-medicalcity/kimi-for-coding` — « Kimi for Coding »
- Clé API : clé dédiée MedicalCity (`provider-kimi-medical`, endpoint amont `https://api.kimi.com/coding/v1`), stockée **uniquement** dans la variable d'environnement secrète Coolify **`KIMI_API_KEY`** (jamais dans Git). Le relais la lit via l'environnement et ne journalise ni en-têtes ni corps.
- Pourquoi un relais interne plutôt que la clé directement dans OpenBot ? Le magasin de fournisseurs personnalisés d'OpenBot exige `safeStorage` (keyring) pour persister une clé ; en conteneur headless sans keyring, un fournisseur avec `secret: null` est accepté et le relais interne injecte la clé côté serveur, en HTTPS vers Kimi.
- **Runtime OpenCode installé** : OpenBot gère son CLI OpenCode dans `/data/.config/OpenBot/provider-runtimes/opencode/linux-x64/<version>/bin/opencode` (installé en 2.6.7 épinglé puis auto-mis à jour par OpenBot en **2.7.0** vérifié `.2.7.0.verified.json`, état `available` dans `logs/providers/providers.log`). Si le volume `openbot-data` est un jour recréé à zéro, cliquer sur **Download OpenCode** dans Réglages → Providers, ou rejouer l'extraction npm officielle `@opencode/cli-linux-x64` épinglée par `native-runtime.lock.json` (sha256 du tgz, du binaire et du LICENSE vérifiés par OpenBot au redémarrage).

### Vérifications réalisées
- `GET http://kimi-gateway:8765/v1/models` depuis le conteneur `openbot` → HTTP 200 (7 modèles amont).
- Chat non-streaming et streaming SSE via `http://kimi-gateway:8765/v1/chat/completions` → HTTP 200.
- Tour complet du binaire OpenCode 2.7.0 (même configuration `OPENCODE_CONFIG_CONTENT` qu'OpenBot, npm `@ai-sdk/openai-compatible`, modèle `kimi-medicalcity/k3`) : prompt « Réponds exactement par : OK-MEDICALCITY » → sortie `OK-MEDICALCITY`, code retour 0.

### Sélection du modèle dans OpenBot
Aucun agent n'existe encore sur un serveur neuf (le modèle se choisit à la création ou dans les réglages de l'agent) :
1. Se connecter à `https://openbot.run/app` (ou l'app desktop OpenBot) avec le compte OpenBot de `richard.yi@medicalcity.ai`.
2. Sélectionner le serveur **MedicalCity-Patient**.
3. Créer un agent ou ouvrir les réglages d'un agent existant → choisir le modèle **Kimi K3** (`kimi-medicalcity/k3`) du fournisseur **Kimi MedicalCity**.


### Agent « Assistant Patient » créé et validé de bout en bout
- Agent **Assistant Patient** (id `agent-7c4190cb-c58b-4390-95f4-0cf423fa32c4`) créé via la Team API officielle du serveur avec `provider = "opencode"`, `model = "kimi-medicalcity/k3"` (Kimi K3, effort `medium`).
- Fichier d’instructions `AGENTS.md` présent dans son espace de travail `/data/OpenBot/Agents/agent-7c4190cb-c58b-4390-95f4-0cf423fa32c4/` : pré-consultation en français avec vouvoiement, non-diagnostic, jamais de prescription, consigne d’urgence 15/112, « Synthèse pour le médecin ».
- Deux échanges réels validés dans OpenBot (messages `itemType = final_answer`, `status = completed`, `activeTurnId = null`), et consommation de tokens confirmée dans `agent_usage_records` (`provider = opencode`, `model = kimi-medicalcity/k3`).
- Un autre agent (« Co-Patient »), créé par l’utilisateur depuis l’interface OpenBot, coexiste sur le même serveur et n’a pas été modifié.

## Configuration SSO Casdoor (oauth2-proxy)
- Issuer OIDC : `https://auth.medicalcity.ai`
- Application Casdoor : `app-openbot-patient` (organisation `medicalcity`, client ID `21862e00e1b3567e3ac4254a`), créée via l'API admin Casdoor.
- Redirect URI enregistrée dans Casdoor : `https://patient.medicalcity.ai/oauth2/callback`.
- Grant types : `authorization_code` (+ `refresh_token`), PKCE **S256** activé, scope `openid profile email`, `--oidc-email-claim=email`.
- Cookie de session : `__Host-openbot` (`Secure`, `HttpOnly`, `SameSite=Lax`, durée 8 h).
- **Liste blanche d'e-mails autorisés** : fichier monté sur l'hôte `/data/coolify/openbot-patient/allowed-users` (monté dans le conteneur en `/etc/oauth2-proxy/allowed-users:ro`).
  - Contenu actuel : les 2 comptes existants de l'organisation Casdoor `medicalcity` (`richard.yi@medicalcity.ai` et le compte Gmail du Dr Yann).
  - **Important** : ce fichier est bind-monté en tant que *fichier unique* (par inode). Pour modifier la liste : écrire le fichier **en place** (sans `mv`) puis faire `docker restart` du conteneur `gateway` (ou redéployer via Coolify).
  - **Piège documenté** : ne jamais passer `--user-id-claim=sub` — alias déprécié de `--oidc-email-claim` qui écrase le claim e-mail par le `sub` (403 `AuthFailure unauthorized`).
- Secrets (`OAUTH2_PROXY_CLIENT_ID`, `OAUTH2_PROXY_CLIENT_SECRET`, `OAUTH2_PROXY_COOKIE_SECRET`, `KIMI_API_KEY`) : stockés dans les variables d'environnement de l'application Coolify `openbot-patient` (jamais dans ce dépôt public).

## Utilisation (2 niveaux d'authentification distincts)
1. **Verrou d'accès au domaine `patient.medicalcity.ai` (SSO MedicalCity)** : protège la page locale de configuration/rattachement OpenBot (`https://patient.medicalcity.ai`).
2. **Pilotage quotidien des agents** : se fait depuis `https://openbot.run/app` (ou app desktop) avec le compte OpenBot rattaché, sans passer par `patient.medicalcity.ai` — le serveur `MedicalCity-Patient` apparaît directement dans la liste des serveurs du compte.

## Profil seccomp et sécurité conteneur
`security_opt` utilise `seccomp=unconfined` car Coolify exécute `docker compose` depuis des répertoires temporaires éphémères (un chemin de fichier `seccomp.json` casse au redéploiement/redémarrage) et le sandbox Electron a besoin de `user namespaces`. Sécurité conservée : utilisateur non-root UID 1000, `no-new-privileges:true`, namespaces Docker.
