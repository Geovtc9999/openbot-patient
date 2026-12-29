# OpenBot Self-Hosted — patient.medicalcity.ai

Déploiement Coolify du serveur OpenBot auto-hébergé officiel (`ghcr.io/openbot-hub/openbot:0.97.0`) protégé par le **SSO Casdoor (`auth.medicalcity.ai`)**.

## Architecture
- `openbot` : serveur OpenBot officiel (hôte d'agents, non-root UID 1000, `shm_size: 1g`, `no-new-privileges:true`, volume persistant `openbot-data` sur `/data`). La page de configuration officielle (`OPENBOT_SETUP_PAGE_PORT=8080`) écoute sur `http://openbot:8080` et n'est **pas** exposée directement à Traefik/Internet.
- `gateway` : `quay.io/oauth2-proxy/oauth2-proxy:v7.15.6` (port 4180, seul service exposé à Traefik pour `https://patient.medicalcity.ai`) qui impose le **login SSO OIDC via Casdoor** avant de transmettre toute requête à `openbot:8080`.

## Configuration SSO Casdoor (oauth2-proxy)
- Issuer OIDC : `https://auth.medicalcity.ai`
- Application Casdoor : `app-openbot-patient` (organisation `medicalcity`, client ID `21862e00e1b3567e3ac4254a`), créée via l'API admin Casdoor.
- Redirect URI enregistrée dans Casdoor : `https://patient.medicalcity.ai/oauth2/callback`.
- Grant types : `authorization_code` (+ `refresh_token`), PKCE **S256** activé, scope `openid profile email`, `--oidc-email-claim=email`.
- Cookie de session : `__Host-openbot` (`Secure`, `HttpOnly`, `SameSite=Lax`, durée 8 h).
- **Liste blanche d'e-mails autorisés** : fichier monté sur l'hôte `/data/coolify/openbot-patient/allowed-users` (monté dans le conteneur en `/etc/oauth2-proxy/allowed-users:ro`).
  - Contenu actuel : les 2 comptes existants de l'organisation Casdoor `medicalcity` (`richard.yi@medicalcity.ai` et le compte Gmail du Dr Yann).
  - **Important** : ce fichier est bind-monté en tant que *fichier unique* (par inode). Pour modifier la liste (ajouter un nouveau médecin) : écrire le fichier **en place** (sans `mv`) puis faire `docker restart` du conteneur `gateway` pour garantir la relecture, ou déployer via Coolify.
  - Ne pas ajouter `--email-domain=*` si l'on veut conserver le filtrage strict par la liste blanche.
  - **Piège documenté** : ne jamais passer `--user-id-claim=sub` — dans oauth2-proxy ce flag est un *alias déprécié* de `--oidc-email-claim` et écrase le claim e-mail par le `sub` (UUID), provoquant un 403 `AuthFailure unauthorized` au callback.
- Secrets OAuth (`OAUTH2_PROXY_CLIENT_ID`, `OAUTH2_PROXY_CLIENT_SECRET`, `OAUTH2_PROXY_COOKIE_SECRET`) : stockés dans les variables d'environnement de l'application Coolify `openbot-patient` (jamais dans ce dépôt public).

## Utilisation (2 niveaux d'authentification distincts)
1. **Verrou d'accès au domaine (SSO MedicalCity)** : ouvrir `https://patient.medicalcity.ai` → redirection automatique vers `auth.medicalcity.ai` → connexion avec un compte Casdoor de l'organisation `medicalcity` autorisé dans la liste blanche.
2. **Rattachement du serveur à un compte OpenBot** : une fois sur la page « Se connecter à OpenBot », saisir l'adresse e-mail du compte OpenBot souhaité → **Envoyer le code** → saisir le code reçu par e-mail. Le serveur s'enregistre auprès du cloud OpenBot et apparaîtra dans les serveurs de ce compte.
3. **Pilotage des agents** : utiliser l'application desktop OpenBot, l'app iPhone ou `https://openbot.run/app` avec le même compte OpenBot et sélectionner ce serveur. Connecter ensuite un provider (Codex, Claude Code, Kimi Code, endpoint OpenAI-compatible, etc.) dans les réglages Providers.

## Profil seccomp et sécurité conteneur
`security_opt` utilise `seccomp=unconfined` car Coolify exécute `docker compose` depuis des répertoires temporaires éphémères (un chemin de fichier `seccomp.json` casse au redéploiement/redémarrage) et le sandbox Electron a besoin de `user namespaces`. Sécurité conservée : utilisateur non-root UID 1000, `no-new-privileges:true`, namespaces Docker.
