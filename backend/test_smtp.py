import os
import smtplib

env_candidates = [".env", "../.env"]
for path in env_candidates:
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

key = os.environ.get("SMTP_PASS", "")
print("Key present:", bool(key), "Len:", len(key))

s = smtplib.SMTP_SSL("smtp.resend.com", 465, timeout=10)
print("Connected to smtp.resend.com:465")
s.login("resend", key)
print("SMTP LOGIN SUCCESS")
s.quit()
