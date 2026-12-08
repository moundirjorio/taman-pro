"""Agent d'alertes par e-mail (gratuit : Gmail par SMTP, sans service payant).

mailer.py  réglages (email-credentials.env) et envoi SMTP
send.py    l'agent : python -m app.agent.send, lancé toutes les 15 minutes par le Planificateur
           de tâches Windows (envoyer-alertes.cmd --auto). Il envoie à chaque utilisateur qui l'a
           demandé un e-mail groupant ses nouvelles alertes non lues.
"""
