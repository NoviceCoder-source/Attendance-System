# Hostinger WordPress integration

The attendance app stays **independent of WordPress**. Ordinary WordPress shared hosting cannot run Django (no long-running Python processes). Host Django on Render or a VPS, then connect it to the WordPress site.

## 1. Subdomain (recommended)

1. Deploy the app (Render or a VPS).
2. In Hostinger **hPanel → Domains → DNS / Nameservers**, add a record:
   - Render: `CNAME attendance → <your-app>.onrender.com`, then add the custom domain in Render (TLS is automatic).
   - VPS: `A attendance → <VPS IP>`, then run certbot (see the VPS guide).
3. On the backend, set:

   ```
   ALLOWED_HOSTS=attendance.example.com
   CSRF_TRUSTED_ORIGINS=https://attendance.example.com
   ```

4. For per-institute branding on its own hostname, set the institute's **Custom domain** (or **Subdomain**) in the platform console.

## 2. Links from WordPress navigation

In **Appearance → Menus**, add custom links:

| Label | URL |
|---|---|
| Student login | `https://attendance.example.com/t/<institute-slug>/` |
| Mark attendance | `https://attendance.example.com/attendance/scan/` |
| Staff login | `https://attendance.example.com/login/` |

`/t/<slug>/` remembers the institute and shows its branded login page.

## 3. Embedding in a page (iframe)

Embedding is **off by default** (`X-Frame-Options: SAMEORIGIN`). To allow your WordPress site:

```
FRAME_ANCESTORS=https://www.example.com,https://example.com
```

Add a *Custom HTML* block:

```html
<iframe src="https://attendance.example.com/t/your-slug/" style="width:100%;min-height:780px;border:0"
        allow="geolocation; camera" title="Attendance"></iframe>
```

Browser limitations:

- **Login cookies inside an iframe from another site** are blocked by some browsers (Safari, and Chrome with third-party-cookie restrictions). Use the same parent domain (`example.com` and `attendance.example.com`), and set `SESSION_COOKIE_SAMESITE=None` together with HTTPS, or simply link instead of embedding.
- **GPS and camera** inside iframes require the `allow="geolocation; camera"` attribute and HTTPS on both sites.
- For the most reliable student experience, link to the app or install it as a PWA rather than embedding.

## 4. REST API widgets

Show branding or data on WordPress pages with the REST API ([api.md](api.md)). Example of a public institute badge that needs no authentication:

```html
<div id="att-brand"></div>
<script>
fetch("https://attendance.example.com/api/v1/branding/your-slug/").then(r => r.json()).then(b => {
  document.getElementById("att-brand").textContent = b.name + " – Student attendance portal";
});
</script>
```

For authenticated calls from the browser, add the WordPress origin to `CORS_ALLOWED_ORIGINS`. Never put API tokens in public WordPress pages.
