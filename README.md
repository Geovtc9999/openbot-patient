# OpenBot Self-Hosted — patient.medicalcity.ai

Déploiement Coolify du serveur OpenBot auto-hébergé officiel (`ghcr.io/openbot-hub/openbot:0.97.0`).

- Mode serveur OpenBot : l'hôte agent tourne dans Docker (`/data` persistant), sans client web hébergé sur ce domaine (le client web officiel est `https://openbot.run/app`).
- Page de configuration officielle activée (`OPENBOT_SETUP_PAGE_PORT=8080`) : connexion par e-mail + code à 6 chiffres pour rattacher le serveur à un compte OpenBot.
- Protection d'accès : authentification HTTP Basic gérée par Traefik/Coolify devant la page de configuration (jusqu'au premier rattachement, la page native refuse toute connexion ultérieure).
- Profil seccomp officiel OpenBot installé en chemin persistant de l'hôte : `/data/coolify/openbot/seccomp.json` (permet le sandbox Electron / user namespaces dans le conteneur).
- Volume de données : `openbot-data` monté sur `/data` (contient `~/.config/OpenBot/openbot.db`, le keyring et les clés de chiffrement — à sauvegarder en un seul bloc conteneur arrêté).
