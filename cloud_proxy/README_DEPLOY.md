# JARVIS Zero-API-Key Backend Proxy (₹0 Cloudflare Workers Guide)

Is setup se aapke users (parents, seniors, beginners) ko **kabhi API key nahi banani padegi** — bilkul official Gemini/ChatGPT app jaisa!

## Kaise Kaam Karta Hai?
```text
User (Sirf ek simple App Access Code / Login)
       ↓
Cloudflare Worker Proxy (FREE ₹0 tier)
       ↓  (Aapki asli API key sirf YAHAN server secret me safe rehti hai!)
Google Gemini API
```

- **Aapki asli Gemini API key kabhi `.exe`, `.apk`, ya source code me nahi jaati!**
- Agar koi user misuse kare, aap bas `APP_ACCESS_CODE` badal dein (10 sec me band!).

---

## Step-by-Step Free Deploy (5 Minute)

1. Free Cloudflare account banayein: https://dash.cloudflare.com
2. Is folder (`cloud_proxy`) me PowerShell kholein aur login karein:
   ```powershell
   npx wrangler login
   ```
3. Apni **NAYI** Gemini API key ko **encrypted Cloudflare secret** me save karein:
   ```powershell
   npx wrangler secret put GEMINI_API_KEY
   ```
4. Apne users ke liye ek simple login code set karein (e.g. `JARVIS-FAMILY-2026`):
   ```powershell
   npx wrangler secret put APP_ACCESS_CODE
   ```
5. Deploy karein!
   ```powershell
   npx wrangler deploy
   ```
   Aapko ek free HTTPS URL milega, jaise:
   `https://jarvis-proxy.<your-name>.workers.dev`

---

## JARVIS App me Kaise Connect Karein?
- **AI Provider:** `Custom OpenAI-Compatible`
- **Base URL:** `https://jarvis-proxy.<your-name>.workers.dev/v1`
- **Model Name:** `gemini-2.5-flash` (ya aapka active model)
- **API Key Vault:** Apna simple `APP_ACCESS_CODE` daalein → `Save Key` → `Test Connection`!

---

## Honest Limits (₹0 Free Tier)
- Cloudflare Workers Free Tier: ~100,000 requests/day (family/friends/small groups ke liye kaafi hai).
- Gemini Free API quota: Google ke free RPM/RPD limits sab users milkar share karenge.
- Public scale (1000+ users) ke liye proper user signup database (Supabase Auth / Firebase Auth) + paid AI API plan zaroori hota hai.
