# OpenBot Self-Hosted — patient.medicalcity.ai

Déploiement Coolify du serveur OpenBot auto-hébergé officiel (`ghcr.io/openbot-hub/openbot:0.97.0`).

- Mode serveur OpenBot : l'hôte agent tourne dans Docker (`/data` persistant), sans client web hébergé sur ce domaine (le client web officiel est `https://openbot.run/app`).
- Page de configuration officielle activée (`OPENBOT_SETUP_PAGE_PORT=8080`) : connexion par e-mail + code de vérification pour rattacher le serveur à un compte OpenBot.
- Protection d'accès : authentification HTTP Basic gérée par Traefik/Coolify devant la page de configuration. Une fois le serveur rattaché à un compte, la page native refuse toute nouvelle connexion.
- Profil seccomp : `seccomp=unconfined` (le sandbox Electron a besoin de user namespaces refusés par le seccomp par défaut). Le profil JSON officiel OpenBot n'est pas monté en chemin de fichier car Coolify exécute `docker compose` depuis des répertoires temporaires de déploiement. Sécurité conservée : utilisateur non-root `openbot` (UID 1000), `no-new-privileges:true`, namespaces d'isolation Docker.
- Volume de données : `openbot-data` monté sur `/data` (contient `~/.config/OpenBot/openbot.db`, le keyring et les clés de chiffrement — à sauvegarder en un seul bloc conteneur arrêté).
