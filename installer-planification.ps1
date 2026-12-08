# Planifie le prix du marche (conseils aux vendeurs) dans le Planificateur de taches Windows (gratuit, sur ce PC) :
# chaque dimanche a 22 h. Lance par installer-planification.cmd.
# Les alertes par e-mail n'ont pas de tache : le site les envoie des leur creation (app/agent/instant.py).
# installer-planification.cmd --supprimer   retire les taches
param([switch]$Supprimer)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$folder = '\TamanPro\'
$market = 'Prix du marche'
$oldAlerts = 'Alertes e-mail'  # ancienne tache (toutes les 2 minutes) : ferait doublon avec l'envoi immediat du site

Unregister-ScheduledTask -TaskPath $folder -TaskName $oldAlerts -Confirm:$false -ErrorAction SilentlyContinue

if ($Supprimer) {
    Unregister-ScheduledTask -TaskPath $folder -TaskName $market -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host 'Taches TamanPro supprimees.'
    return
}

if (-not (Test-Path (Join-Path $root '.venv\Scripts\python.exe'))) {
    Write-Host 'Environnement Python absent. Creez-le avec : python -m venv .venv'
    exit 1
}

# L'estimation de toutes les annonces peut prendre du temps : jusqu'a 2 heures
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"`"$root\actualiser-marche.cmd`" --auto`"" `
    -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At '22:00'
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskPath $folder -TaskName $market -Action $action -Trigger $trigger -Settings $settings `
    -Description 'Taman Pro : prix du marche et conseils de prix aux vendeurs' -Force | Out-Null

Write-Host ''
Write-Host 'Tache creee : prix du marche, chaque dimanche a 22 h (journal : logs\marche.log).'
Write-Host 'Les alertes par e-mail partent depuis le site, des leur creation (journal : logs\agent-alertes.log).'
Write-Host 'Le PC doit etre allume et la session ouverte.'
