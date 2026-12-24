# JARVIS Android `.apk` Build Guide (₹0 Free Cloud Build!)

Aapke Windows laptop (`i3-4030U`, `8 GB RAM`, `C: ~17 GB free`) par heavy Android Studio / Gradle install karne ki zaroorat **nahi hai**!
Hum **GitHub Actions (100% free cloud)** se real installable **`JARVIS-debug.apk`** banayenge!

---

## Step 1: GitHub Par Free Account & Repo Banayein
1. https://github.com par free account banayein aur ek **New Repository** banayein (e.g. `jarvis-mobile`).
2. Is project ka **`mobile_apk/`** folder aur **`.github/workflows/build_android_apk.yml`** file us repo me upload/push karein.
   *(Note: **`data/`**, **`.env`**, aur **API keys kabhi upload mat karna!**)*

## Step 2: Free Cloud APK Build Chalayein
1. GitHub repo me **`Actions`** tab kholein.
2. **`Build JARVIS Android APK`** workflow par click karein → **`Run workflow`** dabayein.
3. ~3–4 minute wait karein (green tick ✅ aa jayega).

## Step 3: `.apk` Download & Phone Me Install Karein
1. Us completed run ke niche **`Artifacts`** section se **`JARVIS-debug-apk`** zip download karein.
2. Extract karke **`app-debug.apk`** apne Android phone me transfer karein.
3. Tap karke install karein (`Install unknown apps` allow karein).

---

## Instant Test (Bina APK Build Kiye — 5 Second!)
Aap `mobile_apk/www/index.html` ko Chrome me kholkar (ya local Wi-Fi server se serve karke) **"Add to Home Screen"** dabakar abhi bhi app jaisa use kar sakte hain!
