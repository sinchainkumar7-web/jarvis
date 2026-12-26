# J.A.R.V.I.S. v1.0 — Backup, Recovery & Troubleshooting

Simple Hinglish recovery steps agar kabhi koi problem aaye.

---

## 1. Local Data Backup & Restore (`data/jarvis.db`)
Saari chat history, non-secret settings, approved folder list, aur audit logs **`data\jarvis.db`** me stored hain (API keys & PIN hash **yahan nahi** hote — wo Windows Credential Manager me safe rehte hain).

- **Backup banane ke liye** (pehle JARVIS band karein):
  ```powershell
  Copy-Item "data\jarvis.db" "D:\JARVIS_Backup\jarvis_backup.db" -Force
  ```
- **Restore karne ke liye:**
  ```powershell
  Copy-Item "D:\JARVIS_Backup\jarvis_backup.db" "data\jarvis.db" -Force
  ```

---

## 2. Bhoola Hua Security PIN Reset Karna
Kyunki PIN salted `scrypt` hash ke roop me **Windows Credential Manager** me save hota hai, plaintext recover nahi ho sakta — par aap safely reset kar sakte hain:
1. Windows Start menu me **`Credential Manager`** kholein.
2. **`Windows Credentials`** → **`Generic Credentials`** me jayein.
3. **`JARVIS_Personal_AI`** entry with **`provider:jarvis-local-pin-hash`** dhoondh kar **`Remove`** karein.
4. JARVIS restart karein → **`Security Logs`** → **`Set / Change PIN`** se naya PIN set karein.

---

## 3. API Key Update ya Delete Karna
- App ke andar **`⚙ Settings`** → **`Save Key`** (ya **`Remove Key`**).
- Manual cleanup: Windows **`Credential Manager`** → `JARVIS_Personal_AI` → remove old provider entry.

---

## 4. Deleted Files Recover Karna
JARVIS kabhi permanent delete (`os.remove`) nahi karta — saari deletions **`send2trash`** se **Windows Recycle Bin** me jaati hain:
1. Desktop par **Recycle Bin** kholein.
2. File par right-click → **`Restore`**.

---

## 5. Kharab ya Hanging Plugin Hatana
Agar koi custom plugin problem kare:
1. JARVIS band karein.
2. **`plugins\<plugin_name>`** folder delete ya move kar dein.
3. JARVIS dobara chalayein — safe startup guaranteed!

---

## 6. Common Errors & Quick Fix

| Error | Reason | Fix |
|---|---|---|
| **HTTP 404 (Endpoint or model not found)** | Free provider ne model ID retire/rename kar diya | `⚙ Settings` → `Model Name` me live free model daalein (e.g. `google/gemma-4-26b-a4b-it:free` ya `nvidia/nemotron-3.5-lightning:free`) → `Save Settings` |
| **HTTP 401 / 403** | API key galat ya revoked hai | `⚙ Settings` → nayi key paste → `Save Key` → `Test Connection` |
| **HTTP 429** | Free tier rate limit hit hua | 1–2 min rukein ya doosra `:free` model select karein |
| **Vosk model missing** | `D:\JARVIS_Models\vosk` me folder missing | Check `D:\JARVIS_Models\vosk\vosk-model-small-en-in-0.4` aur `verify_health.py` chalayein |
| **Offline Mode active error** | Top bar **`Offline Mode`** ON hai | Cloud chat ke liye **`Offline Mode`** OFF karein, ya local commands (`madad`, `list files`, `status`) use karein |
| **App launch nahi ho raha** | `.venv` missing ya broken | PowerShell me `.\.venv\Scripts\python.exe verify_health.py` run karein aur exact output check karein |
