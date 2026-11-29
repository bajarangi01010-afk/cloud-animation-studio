# 1-Click Push to GitHub
param (
    [string]$RepoUrl
)

if (-not $RepoUrl) {
    Write-Host "==========================================================" -ForegroundColor Cyan
    Write-Host "      1-CLICK GITHUB ACTIONS CLOUD DEPLOYER              " -ForegroundColor Cyan
    Write-Host "==========================================================" -ForegroundColor Cyan
    Write-Host "Create a new PRIVATE repository on GitHub named 'cloud-animation-studio'."
    Write-Host "Then paste the HTTPS repository URL below:"
    $RepoUrl = Read-Host "GitHub Repository URL"
}

if (-not $RepoUrl) {
    Write-Host "No URL provided. Exiting." -ForegroundColor Red
    exit 1
}

$repoPath = $PSScriptRoot
Set-Location $repoPath

git branch -M main
$existingRemote = git remote get-url origin 2>$null
if ($existingRemote) {
    git remote set-url origin $RepoUrl
} else {
    git remote add origin $RepoUrl
}

Write-Host "`nPushing code to $RepoUrl..." -ForegroundColor Green
git push -u origin main

if ($LASTEXITCODE -eq 0) {
    Write-Host "`nSUCCESS! Your cloud studio is now on GitHub." -ForegroundColor Green
    Write-Host "Next, add your GitHub Secrets from: C:\Users\aanuk\github_secrets_ready.txt" -ForegroundColor Yellow
} else {
    Write-Host "`nPush failed. Check your GitHub permissions/token." -ForegroundColor Red
}
