# OpenBot Self-Hosted — patient.medicalcity.ai

Déploiement Coolify du serveur OpenBot auto-hébergé officiel (`ghcr.io/openbot-hub/openbot:0.97.0`).

## Architecture
- `openbot` : serveur OpenBot officiel (hôte d'agents, non-root UID 1000, `shm_size: 1g`, `no-new-privileges:true`, volume persistant `openbot-data` sur `/data`). La page de configuration officielle tourne sur `127.0.0.1`/conteneur port `8080` (`OPENBOT_SETUP_PAGE_PORT=8080`) et **n'est pas exposée directement à Internet**.
- `gateway` : reverse-proxy `nginx:1.27-alpine` (port 80 exposé à Traefik) qui applique une **authentification HTTP Basic** avant de transmettre le trafic à `openbot:8080`.
  - Fichiers montés en persistance sur l'hôte : `/data/coolify/openbot-patient/default.conf` et `/data/coolify/openbot-patient/htpasswd` (bind-montés en fichiers — après toute modification de `htpasswd`, faire `docker restart` du conteneur `gateway` pour remonter le fichier et éviter le problème d'inode).
- `security_opt` : `seccomp=unconfined` (requis pour les user namespaces du sandbox Electron dans un conteneur ; `no-new-privileges:true` et UID 1000 restent actifs).

## Utilisation
1. Ouvrir `https://patient.medicalcity.ai` et saisir l'identifiant et le mot de passe Basic Auth (stockés côté exploitation MedicalCity).
2. Sur la page OpenBot : saisir l'adresse e-mail du compte OpenBot → **Send sign-in code** → saisir le code reçu par e-mail. Le serveur se rattache alors à ce compte (une fois rattaché, la page native refuse toute nouvelle connexion).
3. Utiliser ce serveur depuis le client officiel : application OpenBot desktop, application iPhone, ou **https://openbot.run/app** (même e-mail / compte, puis sélectionner le serveur dans la liste). Le client web officiel n'est pas fourni par l'image Docker sur un domaine propre (`docs/docker.md`).
4. Dans l'interface OpenBot, ouvrir les réglages **Providers** pour télécharger / connecter un provider (Codex, Claude Code, Kimi, OpenAI-compatible, etc.).
