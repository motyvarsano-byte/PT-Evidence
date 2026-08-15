<#
.SYNOPSIS
    מחבר את הפרויקט למאגר GitHub ודוחף אליו את הקוד.

.DESCRIPTION
    השלב היחיד בפריסה שקל להיתקע בו. הסקריפט בודק לפני כל פעולה, ואם משהו
    לא תקין הוא אומר בדיוק מה לתקן במקום להיכשל באמצע.

.EXAMPLE
    .\Publish-ToGitHub.ps1 -GitHubUser motyvarsano
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, HelpMessage = "שם המשתמש שלך ב-GitHub")]
    [string]$GitHubUser,

    [string]$RepoName = "pt-evidence"
)

# מכוון: 'Continue' ולא 'Stop'. ב-PowerShell 5.1 כל שורה ש-git כותב ל-stderr
# הופכת ל-ErrorRecord, ותחת 'Stop' זה מפיל את הסקריפט גם כשה-git הצליח
# (למשל "No such remote 'origin'" — מצב תקין לגמרי לפני החיבור הראשון).
# לכן כל שלב קריטי נבדק כאן במפורש דרך $LASTEXITCODE.
$ErrorActionPreference = "Continue"
Set-Location -Path $PSScriptRoot

function Say($text, $color = "White") { Write-Host $text -ForegroundColor $color }

Say ""
Say "=== העלאת PT Evidence ל-GitHub ===" "Cyan"
Say ""

# --- בדיקה 1: git מותקן ---
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Say "git לא מותקן. התקן מ- https://git-scm.com/downloads ופתח מחדש את החלון." "Red"
    exit 1
}

# --- בדיקה 2: אנחנו במאגר git הנכון ---
$top = git rev-parse --show-toplevel
if ($LASTEXITCODE -ne 0 -or -not $top) { Say "התיקייה הזו אינה מאגר git." "Red"; exit 1 }
Say "מאגר: $top" "DarkGray"

# --- בדיקה 3: הענף חייב להיות main (render.yaml מצפה לזה) ---
$branch = (git branch --show-current)
if ($branch -ne "main") {
    Say "הענף הנוכחי הוא '$branch' — Render מצפה ל-'main'. משנה..." "Yellow"
    git branch -M main
    Say "הענף שונה ל-main." "Green"
}

# --- בדיקה 4: הקובץ הסודי לא נדחף בטעות ---
$tracked = (git ls-files) -split "`n"
if ($tracked -contains ".env") {
    Say ""
    Say "עצור! הקובץ .env נמצא במעקב git — המפתח הסודי שלך יגיע ל-GitHub." "Red"
    Say "הרץ:  git rm --cached .env   ואז נסה שוב." "Red"
    exit 1
}
Say "בדיקת סודות: .env אינו במעקב — תקין." "Green"

# --- שמירת שינויים שטרם נשמרו ---
$dirty = (git status --porcelain)
if ($dirty) {
    Say "יש שינויים שלא נשמרו — שומר אותם..." "Yellow"
    git add -A
    git commit -m "Prepare PT Evidence for deployment" | Out-Null
    Say "נשמר." "Green"
} else {
    Say "אין שינויים חדשים לשמור." "DarkGray"
}

# --- חיבור ל-GitHub ---
$url = "https://github.com/$GitHubUser/$RepoName.git"
# `git remote` מדפיס כלום ויוצא 0 כשאין remote — בניגוד ל-`git remote get-url`
# שכותב שגיאה ל-stderr ומפיל את הסקריפט.
$remotes = @(git remote)
$existing = $null
if ($remotes -contains "origin") { $existing = git config --get remote.origin.url }
if ($existing) {
    if ($existing -ne $url) {
        Say "מעדכן את כתובת המאגר מ- $existing ל- $url" "Yellow"
        git remote set-url origin $url
    } else {
        Say "המאגר כבר מחובר ל- $url" "DarkGray"
    }
} else {
    git remote add origin $url
    Say "חובר ל- $url" "Green"
}

# --- דחיפה ---
Say ""
Say "דוחף ל-GitHub... (בפעם הראשונה ייפתח חלון התחברות — אשר אותו)" "Cyan"
git push -u origin main
if ($LASTEXITCODE -ne 0) {
    Say ""
    Say "הדחיפה נכשלה. שתי הסיבות הנפוצות:" "Red"
    Say "  1. המאגר ב-GitHub לא נוצר עדיין — צור אותו ב- https://github.com/new בשם '$RepoName'" "Red"
    Say "  2. המאגר נוצר עם README — הרץ:  git pull --rebase origin main   ואז הרץ אותי שוב" "Red"
    exit 1
}

Say ""
Say "הקוד עלה ל- https://github.com/$GitHubUser/$RepoName" "Green"
Say ""
Say "השלב הבא: פרוס ב-Render." "Cyan"
Say "  1. https://render.com  ->  Sign up with GitHub" "White"
Say "  2. New +  ->  Blueprint  ->  בחר את $RepoName  ->  Connect" "White"
Say "  3. מלא את שלושת הערכים: GEMINI_API_KEY, APP_USERNAME, APP_PASSWORD" "White"
Say "  4. Apply — ותוך כמה דקות תקבל את הכתובת שלך." "White"
Say ""
Say "ההוראות המלאות: PUBLISH-HEBREW.md" "DarkGray"
Say ""
