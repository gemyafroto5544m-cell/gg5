#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
 █████╗ ███████╗██████╗  ██████╗ ████████╗ ██████╗ 
██╔══██╗██╔════╝██╔══██╗██╔═══██╗╚══██╔══╝██╔═══██╗
███████║█████╗  ██████╔╝██║   ██║   ██║   ██║   ██║
██╔══██║██╔══╝  ██╔══██╗██║   ██║   ██║   ██║   ██║
██║  ██║██║     ██║  ██║╚██████╔╝   ██║   ╚██████╔╝
╚═╝  ╚═╝╚═╝     ╚═╝  ╚═╝ ╚═════╝    ╚═╝    ╚═════╝ 
                                                   
██████╗ ███████╗██████╗  ██████╗ ██████╗ ████████╗
██╔══██╗██╔════╝██╔══██╗██╔═══██╗██╔══██╗╚══██╔══╝
██████╔╝█████╗  ██████╔╝██║   ██║██████╔╝   ██║   
██╔══██╗██╔══╝  ██╔══██╗██║   ██║██╔══██╗   ██║   
██║  ██║██║     ██║  ██║╚██████╔╝██║  ██║   ██║   
╚═╝  ╚═╝╚═╝     ╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═╝   ╚═╝   
                                                  
أداة ويب متكاملة لإدارة حسابات تيليجرام وإرسال بلاغات جماعية
تم الإصلاح والتطوير: حل مشكلة توقف السيرفر وإغلاق قاعدة البيانات
تمت الإضافة: دعم الإبلاغ عن رسالة محددة
"""

import os
import sys
import json
import time
import asyncio
import threading
import sqlite3
import secrets
import hashlib
from datetime import datetime
from queue import Queue
from functools import wraps

from flask import Flask, render_template_string, request, redirect, url_for, session, jsonify, Response
from telethon import TelegramClient, errors
from telethon.tl.functions.account import ReportPeerRequest
from telethon.tl.functions.messages import ReportRequest as ReportMessageRequest
import telethon.tl.types as types

# ================== تكوين التطبيق ==================
app = Flask(__name__)
app.config['SECRET_KEY'] = secrets.token_hex(32)

# بيانات تسجيل الدخول
ADMIN_USERNAME = "AFROTO"
ADMIN_PASSWORD = "AFROTO66"

# قاعدة بيانات SQLite
DB_PATH = "afroto_data.db"

# ================== إدارة قاعدة البيانات ==================
import queue as queue_module

_db_conn = None
_db_lock = threading.Lock()
_db_queue = queue_module.Queue()

def _get_conn():
    global _db_conn
    if _db_conn is None:
        _db_conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=60)
        _db_conn.execute("PRAGMA journal_mode=WAL")
        _db_conn.execute("PRAGMA synchronous=NORMAL")
        _db_conn.execute("PRAGMA busy_timeout=10000")
        _db_conn.row_factory = sqlite3.Row
    return _db_conn

def _db_worker():
    while True:
        task = _db_queue.get()
        if task is None:
            break
        sql, params, result_box = task
        try:
            with _db_lock:
                conn = _get_conn()
                conn.execute(sql, params)
                conn.commit()
            result_box.append(True)
        except Exception as e:
            print(f"[DB Error] {e}")
            result_box.append(False)
        finally:
            _db_queue.task_done()

_db_thread = threading.Thread(target=_db_worker, daemon=True)
_db_thread.start()

def db_execute(sql, params=()):
    box = []
    _db_queue.put((sql, params, box))
    _db_queue.join()
    return box[0] if box else False

def db_query(sql, params=()):
    with _db_lock:
        conn = _get_conn()
        cur = conn.execute(sql, params)
        return cur.fetchall()

def _hash_pw(password, salt):
    return hashlib.sha256((salt + password).encode()).hexdigest()

def init_db():
    with _db_lock:
        conn = _get_conn()
        conn.execute('''CREATE TABLE IF NOT EXISTS accounts
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      phone TEXT UNIQUE,
                      session_file TEXT,
                      first_name TEXT,
                      username TEXT,
                      api_id INTEGER,
                      api_hash TEXT,
                      owner_user_id INTEGER,
                      created_at TEXT)''')
        acols = [r[1] for r in conn.execute("PRAGMA table_info(accounts)").fetchall()]
        for col, defn in [('api_id','INTEGER'), ('api_hash','TEXT'), ('owner_user_id','INTEGER')]:
            if col not in acols:
                conn.execute(f"ALTER TABLE accounts ADD COLUMN {col} {defn}")
        
        conn.execute('''CREATE TABLE IF NOT EXISTS users
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      username TEXT UNIQUE,
                      password_hash TEXT,
                      salt TEXT,
                      role TEXT DEFAULT "user",
                      is_active INTEGER DEFAULT 1,
                      created_by_id INTEGER,
                      created_at TEXT)''')
        
        exists = conn.execute("SELECT id FROM users WHERE username='afroto'").fetchone()
        if not exists:
            salt = secrets.token_hex(16)
            ph = _hash_pw("afroto66", salt)
            conn.execute("INSERT INTO users (username,password_hash,salt,role,is_active,created_at) VALUES (?,?,?,'superadmin',1,?)",
                         ("afroto", ph, salt, datetime.now().isoformat()))
        conn.commit()

init_db()

# ================== دوال المستخدمين ==================
def get_user_by_username(username):
    rows = db_query("SELECT id,username,password_hash,salt,role,is_active FROM users WHERE username=?", (username,))
    if not rows: return None
    r = rows[0]
    return {'id':r[0],'username':r[1],'password_hash':r[2],'salt':r[3],'role':r[4],'is_active':r[5]}

def get_user_by_id(uid):
    rows = db_query("SELECT id,username,role,is_active,created_at FROM users WHERE id=?", (uid,))
    if not rows: return None
    r = rows[0]
    return {'id':r[0],'username':r[1],'role':r[2],'is_active':r[3],'created_at':r[4]}

def get_all_users():
    rows = db_query("""SELECT u.id,u.username,u.role,u.is_active,u.created_at,
                              c.username as created_by,
                              COUNT(a.id) as acc_count
                       FROM users u
                       LEFT JOIN users c ON c.id=u.created_by_id
                       LEFT JOIN accounts a ON a.owner_user_id=u.id
                       GROUP BY u.id ORDER BY u.id""")
    return [{'id':r[0],'username':r[1],'role':r[2],'is_active':r[3],'created_at':r[4],
             'created_by':r[5] or 'النظام','acc_count':r[6]} for r in rows]

def create_user(username, password, role, created_by_id):
    salt = secrets.token_hex(16)
    ph = _hash_pw(password, salt)
    db_execute("INSERT INTO users (username,password_hash,salt,role,is_active,created_by_id,created_at) VALUES (?,?,?,?,1,?,?)",
               (username, ph, salt, role, created_by_id, datetime.now().isoformat()))

def delete_user(uid):
    db_execute("DELETE FROM accounts WHERE owner_user_id=?", (uid,))
    db_execute("DELETE FROM users WHERE id=?", (uid,))

def toggle_user_active(uid):
    db_execute("UPDATE users SET is_active = 1-is_active WHERE id=?", (uid,))

def change_user_password(uid, new_password):
    salt = secrets.token_hex(16)
    ph = _hash_pw(new_password, salt)
    db_execute("UPDATE users SET password_hash=?,salt=? WHERE id=?", (ph, salt, uid))

# ================== دوال الحسابات ==================
def get_accounts(owner_user_id=None):
    if owner_user_id is not None:
        rows = db_query("SELECT id,phone,first_name,username,api_id,api_hash FROM accounts WHERE owner_user_id=?", (owner_user_id,))
    else:
        rows = db_query("SELECT id,phone,first_name,username,api_id,api_hash FROM accounts")
    return [{'id':r[0],'phone':r[1],'first_name':r[2],'username':r[3],'api_id':r[4],'api_hash':r[5]} for r in rows]

def get_all_accounts_with_owners():
    rows = db_query("""SELECT a.id,a.phone,a.first_name,a.username,a.api_id,a.api_hash,
                              u.username as owner
                       FROM accounts a
                       LEFT JOIN users u ON u.id=a.owner_user_id
                       ORDER BY a.id""")
    return [{'id':r[0],'phone':r[1],'first_name':r[2],'username':r[3],'api_id':r[4],'api_hash':r[5],'owner':r[6] or '—'} for r in rows]

def save_account_to_db(phone, first_name, username, api_id, api_hash, owner_user_id=None):
    session_name = f"sessions/acc_{phone.replace('+', '')}"
    uname = username if username else "بدون معرف"
    rows = db_query("SELECT id FROM accounts WHERE phone=?", (phone,))
    if rows:
        db_execute("UPDATE accounts SET first_name=?,username=?,api_id=?,api_hash=?,owner_user_id=? WHERE phone=?",
                   (first_name, uname, api_id, api_hash, owner_user_id, phone))
    else:
        db_execute("INSERT INTO accounts (phone,session_file,first_name,username,api_id,api_hash,owner_user_id,created_at) VALUES (?,?,?,?,?,?,?,?)",
                   (phone, session_name, first_name, uname, api_id, api_hash, owner_user_id, datetime.now().isoformat()))

def delete_account(acc_id):
    db_execute("DELETE FROM accounts WHERE id=?", (acc_id,))

def get_account_by_id(acc_id):
    rows = db_query("SELECT phone,first_name,api_id,api_hash FROM accounts WHERE id=?", (acc_id,))
    if not rows: return None
    r = rows[0]
    return {'phone':r[0],'first_name':r[1],'api_id':r[2],'api_hash':r[3]}

# ================== دوال تيليجرام ==================
API_ID = 16748685
API_HASH = 'f0c8f7e4a7a50b5c64fd5243a256fd2f'

API_ID = os.environ.get('API_ID', API_ID)
API_HASH = os.environ.get('API_HASH', API_HASH)

try:
    API_ID = int(API_ID)
except (ValueError, TypeError):
    print("خطأ: API_ID يجب أن يكون رقماً.")
    sys.exit(1)

def send_code_sync(phone, api_id, api_hash):
    session_name = f"sessions/acc_{phone.replace('+', '')}"
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    
    async def _process():
        client = TelegramClient(session_name, api_id, api_hash)
        await client.connect()
        try:
            if await client.is_user_authorized():
                return "authorized", None
            res = await client.send_code_request(phone)
            return "sent", res.phone_code_hash
        finally:
            await client.disconnect()
            
    try:
        return loop.run_until_complete(_process())
    finally:
        loop.close()

def verify_code_sync(phone, code, phone_code_hash, api_id, api_hash, password=None):
    session_name = f"sessions/acc_{phone.replace('+', '')}"
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    
    async def _process():
        client = TelegramClient(session_name, api_id, api_hash)
        await client.connect()
        try:
            try:
                await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
            except errors.SessionPasswordNeededError:
                if password:
                    await client.sign_in(password=password)
                else:
                    return False, "password_needed"
            except Exception as e:
                return False, str(e)
                
            me = await client.get_me()
            return True, {'first_name': me.first_name, 'username': me.username}
        finally:
            await client.disconnect()
            
    try:
        return loop.run_until_complete(_process())
    finally:
        loop.close()

def get_me_sync(phone, api_id, api_hash):
    session_name = f"sessions/acc_{phone.replace('+', '')}"
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    
    async def _process():
        client = TelegramClient(session_name, api_id, api_hash)
        await client.connect()
        try:
            me = await client.get_me()
            return {'first_name': me.first_name, 'username': me.username}
        finally:
            await client.disconnect()
            
    try:
        return loop.run_until_complete(_process())
    finally:
        loop.close()

# ================== أسباب الإبلاغ ==================
REASON_OBJECTS = {}
for key, cls_name in [
    ("spam",             "InputReportReasonSpam"),
    ("pornography",      "InputReportReasonPornography"),
    ("violence",         "InputReportReasonViolence"),
    ("child_abuse",      "InputReportReasonChildAbuse"),
    ("fake_account",     "InputReportReasonFake"),
    ("copyright",        "InputReportReasonCopyright"),
    ("illegal_drugs",    "InputReportReasonIllegalDrugs"),
    ("personal_details", "InputReportReasonPersonalDetails"),
    ("other",            "InputReportReasonOther"),
]:
    cls = getattr(types, cls_name, None)
    if cls:
        REASON_OBJECTS[key] = cls()

REASON_MAP = {
    "dislike":                   "other",
    "fake_info":                 "fake_account",
    "insults_misleading":        "other",
    "promoting_illegal":         "other",
    "promoting_other":           "other",
    "impersonation":             "fake_account",
    "financial_fraud":           "other",
    "malware_phishing":          "other",
    "fraudulent_seller":         "other",
    "not_violating_remove":      "other",
    "harassment":                "spam",
    "scam":                      "other",
    "weapons":                   "illegal_drugs",
    "drugs":                     "illegal_drugs",
    "fake_documents":            "fake_account",
    "counterfeit_money":         "fake_account",
    "hacking_tools":             "other",
    "counterfeit_merchandise":   "other",
    "other_illegal_goods":       "other",
    "child_sexual_abuse":        "child_abuse",
    "child_physical_abuse":      "child_abuse",
    "suspicious_drawings":       "other",
    "extreme_violence":          "violence",
    "hate_speech":               "other",
    "incitement_violence":       "violence",
    "organized_crime":           "other",
    "terrorism":                 "other",
    "animal_cruelty":            "violence",
    "unauthorized_sexual":       "pornography",
    "non_consensual_sexual":     "pornography",
    "other_illegal_sexual":      "pornography",
    "private_images":            "personal_details",
    "phone_number":              "personal_details",
    "address":                   "personal_details",
    "stolen_documents":          "personal_details",
    "other_personal_info":       "personal_details",
}

def resolve_reason(key):
    mapped = REASON_MAP.get(key, key)
    obj = REASON_OBJECTS.get(mapped) or REASON_OBJECTS.get(key)
    return obj if obj else REASON_OBJECTS.get("other")

# ================== الإبلاغ ==================
async def report_from_account(session_file, target, reason_key, report_count, delay, status_queue, account_phone, report_message, api_id, api_hash):
    client = TelegramClient(session_file, api_id, api_hash)
    reason_obj = resolve_reason(reason_key)
    if not reason_obj:
        reason_obj = types.InputReportReasonSpam()
    
    success = 0
    failed = 0
    try:
        await client.connect()
        if not await client.is_user_authorized():
            status_queue.put({'phone': account_phone, 'status': 'error', 'message': "الحساب غير مصرح به"})
            await client.disconnect()
            return {'success': 0, 'failed': 0}

        try:
            entity = await client.get_entity(target)
        except Exception as e:
            status_queue.put({'phone': account_phone, 'status': 'error', 'message': f"الهدف غير صالح: {str(e)[:50]}"})
            await client.disconnect()
            return {'success': 0, 'failed': 0}
        
        i = 0
        while True:
            if report_count > 0 and i >= report_count:
                break
            try:
                await client(ReportPeerRequest(
                    peer=entity,
                    reason=reason_obj,
                    message=report_message
                ))
                success += 1
                status_queue.put({'phone': account_phone, 'status': 'success', 'message': f"تم الإبلاغ عن القناة #{i+1}"})
            except errors.FloodWaitError as e:
                status_queue.put({'phone': account_phone, 'status': 'flood', 'message': f"انتظار {e.seconds} ثانية"})
                await asyncio.sleep(min(e.seconds, 60))
                try:
                    await client(ReportPeerRequest(
                        peer=entity,
                        reason=reason_obj,
                        message=report_message
                    ))
                    success += 1
                    status_queue.put({'phone': account_phone, 'status': 'success', 'message': f"تم بعد الانتظار #{i+1}"})
                except Exception as e2:
                    failed += 1
                    status_queue.put({'phone': account_phone, 'status': 'failed', 'message': f"فشل: {str(e2)[:50]}"})
            except Exception as e:
                failed += 1
                status_queue.put({'phone': account_phone, 'status': 'failed', 'message': str(e)[:50]})
            
            await asyncio.sleep(delay)
            i += 1
            
        await client.disconnect()
    except Exception as e:
        status_queue.put({'phone': account_phone, 'status': 'critical', 'message': str(e)[:50]})
    
    return {'success': success, 'failed': failed}

async def report_message_from_account(session_file, target, message_id, reason_key, report_count, delay, status_queue, account_phone, report_message, api_id, api_hash):
    client = TelegramClient(session_file, api_id, api_hash)
    reason_obj = resolve_reason(reason_key)
    if not reason_obj:
        reason_obj = types.InputReportReasonSpam()
    
    success = 0
    failed = 0
    try:
        await client.connect()
        if not await client.is_user_authorized():
            status_queue.put({'phone': account_phone, 'status': 'error', 'message': "الحساب غير مصرح به"})
            await client.disconnect()
            return {'success': 0, 'failed': 0}

        try:
            entity = await client.get_entity(target)
        except Exception as e:
            status_queue.put({'phone': account_phone, 'status': 'error', 'message': f"الهدف غير صالح: {str(e)[:50]}"})
            await client.disconnect()
            return {'success': 0, 'failed': 0}
        
        i = 0
        while True:
            if report_count > 0 and i >= report_count:
                break
            try:
                await client(ReportMessageRequest(
                    peer=entity,
                    id=[message_id],
                    reason=reason_obj,
                    message=report_message
                ))
                success += 1
                status_queue.put({'phone': account_phone, 'status': 'success', 'message': f"تم الإبلاغ عن الرسالة #{i+1} (ID: {message_id})"})
            except errors.FloodWaitError as e:
                status_queue.put({'phone': account_phone, 'status': 'flood', 'message': f"انتظار {e.seconds} ثانية"})
                await asyncio.sleep(min(e.seconds, 60))
                try:
                    await client(ReportMessageRequest(
                        peer=entity,
                        id=[message_id],
                        reason=reason_obj,
                        message=report_message
                    ))
                    success += 1
                    status_queue.put({'phone': account_phone, 'status': 'success', 'message': f"تم بعد الانتظار #{i+1}"})
                except Exception as e2:
                    failed += 1
                    status_queue.put({'phone': account_phone, 'status': 'failed', 'message': f"فشل: {str(e2)[:50]}"})
            except Exception as e:
                failed += 1
                status_queue.put({'phone': account_phone, 'status': 'failed', 'message': str(e)[:50]})
            
            await asyncio.sleep(delay)
            i += 1
            
        await client.disconnect()
    except Exception as e:
        status_queue.put({'phone': account_phone, 'status': 'critical', 'message': str(e)[:50]})
    
    return {'success': success, 'failed': failed}

def start_mass_report(selected_accounts, target, message_id, report_type, reason_key, reports_per_account, delay, report_message):
    status_queue = Queue()
    
    def run_in_thread():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        tasks = []
        for acc in selected_accounts:
            session_file = f"sessions/acc_{acc['phone'].replace('+', '')}"
            if not os.path.exists(session_file + '.session'):
                status_queue.put({'phone': acc['phone'], 'status': 'error', 'message': "ملف الجلسة مفقود"})
                continue
            
            if report_type == 'message' and message_id:
                task = report_message_from_account(session_file, target, message_id, reason_key, reports_per_account, delay, status_queue, acc['phone'], report_message, acc['api_id'], acc['api_hash'])
            else:
                task = report_from_account(session_file, target, reason_key, reports_per_account, delay, status_queue, acc['phone'], report_message, acc['api_id'], acc['api_hash'])
            tasks.append(task)
            
        if tasks:
            loop.run_until_complete(asyncio.gather(*tasks))
        status_queue.put(None)
        loop.close()

    thread = threading.Thread(target=run_in_thread)
    thread.daemon = True
    thread.start()
    return status_queue

# ================== Decorators ==================
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('user_id'):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('user_id'):
            return redirect(url_for('login'))
        if session.get('role') not in ('admin', 'superadmin'):
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated_function

def superadmin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('user_id'):
            return redirect(url_for('login'))
        if session.get('role') != 'superadmin':
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated_function

# ================== قالب تسجيل الدخول ==================
LOGIN_TEMPLATE = """
<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>AFROTO | دخول</title>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Cairo:wght@400;700;900&display=swap');
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            background: linear-gradient(135deg, #0a0a0a 0%, #1a0000 50%, #0a0505 100%);
            font-family: 'Cairo', monospace;
            display: flex;
            justify-content: center;
            align-items: center;
            height: 100vh;
            overflow: hidden;
            position: relative;
        }
        body::before {
            content: '';
            position: absolute;
            width: 200%;
            height: 200%;
            background: repeating-linear-gradient(0deg, rgba(255,0,0,0.03) 0px, rgba(255,0,0,0.03) 2px, transparent 2px, transparent 6px);
            animation: scan 8s linear infinite;
            pointer-events: none;
        }
        @keyframes scan {
            0% { transform: translateY(-50%); }
            100% { transform: translateY(0%); }
        }
        .glitch-bg {
            position: absolute;
            width: 100%;
            height: 100%;
            background: radial-gradient(circle at center, rgba(255,0,0,0.15) 0%, transparent 70%);
            pointer-events: none;
        }
        .login-container {
            background: rgba(10, 10, 20, 0.95);
            backdrop-filter: blur(10px);
            padding: 45px;
            border-radius: 20px;
            box-shadow: 0 0 50px rgba(255,0,0,0.5), inset 0 0 20px rgba(255,0,0,0.1);
            width: 420px;
            text-align: center;
            border: 1px solid rgba(255,0,0,0.3);
            z-index: 1;
            animation: fadeInUp 0.6s ease-out;
        }
        @keyframes fadeInUp {
            from {
                opacity: 0;
                transform: translateY(30px);
            }
            to {
                opacity: 1;
                transform: translateY(0);
            }
        }
        h1 {
            font-size: 48px;
            font-weight: 900;
            background: linear-gradient(45deg, #ff0000, #ff3333, #ff0000);
            -webkit-background-clip: text;
            background-clip: text;
            color: transparent;
            text-shadow: 0 0 15px rgba(255,0,0,0.5);
            letter-spacing: 5px;
            margin-bottom: 10px;
        }
        .sub {
            color: #00ff41;
            font-size: 12px;
            letter-spacing: 3px;
            margin-bottom: 30px;
            text-shadow: 0 0 5px #00ff41;
            font-family: monospace;
        }
        input {
            width: 100%;
            padding: 14px 18px;
            margin: 12px 0;
            background: rgba(0, 0, 0, 0.6);
            border: 1px solid #ff3333;
            color: #00ff41;
            border-radius: 8px;
            font-size: 16px;
            transition: all 0.3s ease;
            font-family: monospace;
        }
        input:focus {
            outline: none;
            border-color: #00ff41;
            box-shadow: 0 0 15px rgba(0,255,65,0.3);
            background: rgba(0, 0, 0, 0.8);
        }
        input::placeholder {
            color: #ff6666;
            font-family: monospace;
        }
        button {
            background: linear-gradient(90deg, #ff0000, #cc0000);
            color: white;
            border: none;
            padding: 14px;
            width: 100%;
            border-radius: 8px;
            cursor: pointer;
            font-weight: bold;
            font-size: 18px;
            margin-top: 20px;
            transition: all 0.3s ease;
            text-transform: uppercase;
            letter-spacing: 2px;
            font-family: monospace;
        }
        button:hover {
            background: linear-gradient(90deg, #ff3333, #ff0000);
            box-shadow: 0 0 20px rgba(255,0,0,0.5);
            transform: scale(1.02);
        }
        .error {
            color: #ff4444;
            margin-top: 15px;
            font-size: 14px;
            text-shadow: 0 0 5px rgba(255,0,0,0.5);
        }
        .matrix-text {
            position: absolute;
            bottom: 20px;
            left: 0;
            right: 0;
            text-align: center;
            color: rgba(0,255,65,0.3);
            font-size: 10px;
            font-family: monospace;
        }
    </style>
</head>
<body>
    <div class="glitch-bg"></div>
    <div class="login-container">
        <h1>AFROTO</h1>
        <div class="sub">››› REPORT SYSTEM ‹‹‹</div>
        <form method="post">
            <input type="text" name="username" placeholder="USERNAME" required>
            <input type="password" name="password" placeholder="PASSWORD" required>
            <button type="submit">› ENTER ‹</button>
        </form>
        {% if error %}<div class="error">⚠ {{ error }} ⚠</div>{% endif %}
    </div>
    <div class="matrix-text">[ SYSTEM READY ] ››› HACK THE PLANET ‹‹‹</div>
</body>
</html>
"""

# ================== قالب لوحة التحكم الرئيسية ==================
DASHBOARD_TEMPLATE = """
<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>AFROTO | لوحة الهجوم</title>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Cairo:wght@400;700;900&display=swap');
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            background: #0a0505;
            font-family: 'Cairo', monospace;
            padding: 20px;
            position: relative;
        }
        body::before {
            content: '';
            position: fixed;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            background: repeating-linear-gradient(0deg, rgba(255,0,0,0.03) 0px, rgba(255,0,0,0.03) 1px, transparent 1px, transparent 4px);
            pointer-events: none;
            z-index: 9999;
        }
        .container { max-width: 1600px; margin: auto; }
        .header {
            background: linear-gradient(135deg, #1a0505, #0a0202);
            border-bottom: 3px solid #ff0000;
            padding: 20px 30px;
            margin-bottom: 25px;
            border-radius: 15px 15px 0 0;
            box-shadow: 0 5px 20px rgba(255,0,0,0.2);
        }
        .header h1 {
            font-size: 42px;
            font-weight: 900;
            background: linear-gradient(45deg, #ff0000, #ff4444, #ff0000);
            -webkit-background-clip: text;
            background-clip: text;
            color: transparent;
            display: inline-block;
            text-shadow: 0 0 10px rgba(255,0,0,0.5);
        }
        .header .badge {
            background: #00ff41;
            color: #000;
            padding: 5px 15px;
            border-radius: 20px;
            font-size: 12px;
            font-weight: bold;
            margin-right: 15px;
        }
        .grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(450px, 1fr));
            gap: 25px;
        }
        .card {
            background: rgba(15, 10, 15, 0.95);
            backdrop-filter: blur(5px);
            border-radius: 15px;
            padding: 25px;
            border: 1px solid rgba(255,0,0,0.3);
            box-shadow: 0 5px 20px rgba(0,0,0,0.5);
            transition: transform 0.3s ease, box-shadow 0.3s ease;
        }
        .card:hover {
            transform: translateY(-5px);
            box-shadow: 0 10px 30px rgba(255,0,0,0.2);
            border-color: #ff0000;
        }
        .card h2 {
            color: #ff3333;
            border-right: 4px solid #ff0000;
            padding-right: 15px;
            margin-bottom: 20px;
            font-size: 22px;
        }
        input, select, textarea, button {
            width: 100%;
            padding: 12px 15px;
            margin: 10px 0;
            background: #1a0f0f;
            border: 1px solid #ff3333;
            color: #00ff41;
            border-radius: 8px;
            font-size: 14px;
            transition: all 0.3s ease;
            font-family: monospace;
        }
        input:focus, select:focus, textarea:focus {
            outline: none;
            border-color: #00ff41;
            box-shadow: 0 0 10px rgba(0,255,65,0.3);
        }
        button {
            background: linear-gradient(90deg, #ff0000, #cc0000);
            color: white;
            font-weight: bold;
            cursor: pointer;
            border: none;
        }
        button:hover {
            background: linear-gradient(90deg, #ff3333, #ff0000);
            box-shadow: 0 0 15px rgba(255,0,0,0.5);
        }
        button:disabled {
            background: #444;
            cursor: not-allowed;
            box-shadow: none;
        }
        .accounts-list {
            max-height: 350px;
            overflow-y: auto;
            background: #0a0505;
            border-radius: 10px;
            padding: 10px;
        }
        .account-item {
            background: #1a0f0f;
            margin: 8px 0;
            padding: 12px;
            border-radius: 8px;
            display: flex;
            align-items: center;
            border: 1px solid #ff3333;
            transition: all 0.2s;
        }
        .account-item:hover {
            background: #2a1515;
            border-color: #ff6666;
        }
        .account-check {
            width: auto;
            margin-left: 15px;
            transform: scale(1.2);
        }
        .console {
            background: #050505;
            color: #00ff41;
            font-family: 'Courier New', monospace;
            height: 450px;
            overflow-y: scroll;
            padding: 20px;
            border-radius: 10px;
            font-size: 13px;
            border: 1px solid #ff0000;
            box-shadow: inset 0 0 20px rgba(0,0,0,0.5);
        }
        .console-entry {
            margin: 5px 0;
            padding: 5px;
            border-bottom: 1px solid #1a1a1a;
            font-family: monospace;
        }
        .console-entry.success { color: #00ff41; text-shadow: 0 0 3px #00ff41; }
        .console-entry.failed { color: #ff4444; }
        .console-entry.flood { color: #ffaa00; }
        .console-entry.info { color: #00aaff; }
        .actions { display: flex; gap: 12px; margin-top: 15px; }
        .actions button { flex: 1; }
        .radio-group {
            display: flex;
            gap: 25px;
            margin: 15px 0;
            align-items: center;
        }
        .radio-group label {
            display: flex;
            align-items: center;
            gap: 8px;
            cursor: pointer;
            color: #ff8888;
        }
        .radio-group input {
            width: auto;
            margin: 0;
        }
        .help-text {
            font-size: 11px;
            color: #ff6666;
            margin-top: 5px;
        }
        .modal {
            display: none;
            position: fixed;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            background: rgba(0,0,0,0.9);
            z-index: 10000;
            justify-content: center;
            align-items: center;
        }
        .modal-content {
            background: #1a0f0f;
            padding: 35px;
            border-radius: 15px;
            border: 2px solid #ff0000;
            width: 400px;
            text-align: center;
        }
        .status-led {
            display: inline-block;
            width: 10px;
            height: 10px;
            border-radius: 50%;
            animation: pulse 1s infinite;
            margin-left: 10px;
        }
        @keyframes pulse {
            0%, 100% { opacity: 1; box-shadow: 0 0 5px #ff0000; }
            50% { opacity: 0.5; }
        }
        ::-webkit-scrollbar {
            width: 8px;
        }
        ::-webkit-scrollbar-track {
            background: #1a0f0f;
        }
        ::-webkit-scrollbar-thumb {
            background: #ff0000;
            border-radius: 4px;
        }
        .btn-admin {
            background: #ff6600;
            margin-right: 10px;
        }
    </style>
</head>
<body>
<div class="container">
    <div class="header">
        <div style="display: flex; justify-content: space-between; align-items: center;">
            <div>
                <h1>⎯ AFROTO ⎯</h1>
                <div style="color: #00ff41; font-size: 12px; margin-top: 5px;">››› MASS REPORT ENGINE ‹‹‹</div>
            </div>
            <div style="display: flex; gap: 12px; align-items: center;">
                <span style="color: #00ff41; font-family: monospace;">{{ current_user }} [{{ role }}]</span>
                {% if role in ('admin','superadmin') %}
                <a href="/admin" class="btn-admin" style="background:#ff6600; padding:8px 20px; border-radius:8px; text-decoration:none; color:white; font-weight:bold;">🛡️ ADMIN</a>
                {% endif %}
                <a href="/logout" style="background:#333; padding:8px 20px; border-radius:8px; text-decoration:none; color:#ff6666;">EXIT</a>
            </div>
        </div>
    </div>

    <div class="grid">
        <div class="card">
            <h2>📱 ACCOUNTS</h2>
            <form id="add-account-form">
                <input type="text" id="phone-input" placeholder="+xxxxxxxxxxxx" required>
                <input type="number" id="api-id-input" placeholder="API ID" required>
                <input type="text" id="api-hash-input" placeholder="API HASH" required>
                <button type="submit" id="add-acc-btn">➕ ADD ACCOUNT</button>
            </form>
            
            <div class="accounts-list" id="accounts-list">
                {% for acc in accounts %}
                <div class="account-item">
                    <input type="checkbox" class="account-check" value="{{ acc.id }}">
                    <div>
                        <strong style="color:#ff6666;">{{ acc.first_name }}</strong> <span style="color:#aaa;">(@{{ acc.username }})</span><br>
                        <small style="color:#00ff41;" dir="ltr">{{ acc.phone }}</small>
                    </div>
                </div>
                {% else %}
                <div style="color:#ff6666; text-align:center; padding: 20px;">⚠ NO ACCOUNTS</div>
                {% endfor %}
            </div>
            <div class="actions">
                <button id="select-all" style="background:#333;">✓ SELECT ALL</button>
                <button id="deselect-all" style="background:#333;">✗ CLEAR</button>
            </div>
        </div>

        <div class="card">
            <h2>🎯 ATTACK SETUP</h2>
            <form id="report-form">
                <input type="text" id="target" placeholder="TARGET USERNAME/CHANNEL (without @)" required>
                
                <div class="radio-group">
                    <label><input type="radio" name="report-type" value="peer" checked> 📢 REPORT CHANNEL/GROUP</label>
                    <label><input type="radio" name="report-type" value="message"> 💬 REPORT SPECIFIC MESSAGE</label>
                </div>
                
                <div id="message-id-field" style="display: none;">
                    <input type="text" id="message-id" placeholder="MESSAGE ID" dir="ltr">
                    <div class="help-text">💡 Get message ID from link: t.me/username/123</div>
                </div>
                
                <select id="reason">
                    <optgroup label="━━ GENERAL ━━">
                        <option value="dislike">Dislike</option>
                        <option value="spam">Spam / Harassment</option>
                        <option value="scam">Scam / Fraud</option>
                        <option value="copyright">Copyright</option>
                        <option value="other">Other</option>
                    </optgroup>
                    <optgroup label="━━ ILLEGAL ━━">
                        <option value="violence">Violence</option>
                        <option value="drugs">Drugs</option>
                        <option value="child_abuse">Child Abuse</option>
                        <option value="pornography">Pornography</option>
                    </optgroup>
                    <optgroup label="━━ FAKE / IMPERSONATION ━━">
                        <option value="fake_account">Fake Account</option>
                        <option value="impersonation">Impersonation</option>
                    </optgroup>
                </select>
                <textarea id="report-message" placeholder="REPORT MESSAGE" rows="3"></textarea>
                <input type="number" id="count" placeholder="REPORTS PER ACCOUNT (0 = infinite)" min="0" value="1">
                <input type="number" id="delay" placeholder="DELAY (seconds)" step="any" min="0" value="2.0">
                <div class="actions">
                    <button type="submit" id="start-btn">🚀 START ATTACK</button>
                    <button type="button" id="stop-btn" style="background:#555;" disabled>⏹️ STOP</button>
                </div>
            </form>
        </div>

        <div class="card" style="grid-column: span 2;">
            <h2>📟 CONSOLE <span class="status-led" style="background:#00ff41;"></span></h2>
            <div id="console" class="console">
                <div class="console-entry info">[>] AFROTO SYSTEM INITIALIZED</div>
                <div class="console-entry info">[>] READY FOR OPERATION</div>
            </div>
        </div>
    </div>
</div>

<div id="verify-modal" class="modal">
    <div class="modal-content">
        <h3 style="color:#ff3333;">⚡ VERIFICATION REQUIRED</h3>
        <p id="verify-phone-display" dir="ltr" style="color:#00ff41;"></p>
        <input type="hidden" id="verify-phone">
        <input type="hidden" id="verify-hash">
        <input type="hidden" id="verify-api-id">
        <input type="hidden" id="verify-api-hash">
        <div id="code-section">
            <input type="text" id="verify-code" placeholder="Telegram Code">
        </div>
        <div id="password-section" style="display:none;">
            <input type="password" id="verify-password" placeholder="2FA Password">
        </div>
        <div class="actions" style="margin-top:20px;">
            <button id="verify-btn" style="background:#ff0000;">VERIFY</button>
            <button id="cancel-verify-btn" style="background:#333;">CANCEL</button>
        </div>
    </div>
</div>

<script>
    let eventSource = null;
    let attackActive = false;

    const reportTypeRadios = document.querySelectorAll('input[name="report-type"]');
    const messageIdField = document.getElementById('message-id-field');
    
    reportTypeRadios.forEach(radio => {
        radio.addEventListener('change', function() {
            messageIdField.style.display = this.value === 'message' ? 'block' : 'none';
        });
    });

    function addConsoleMessage(type, text) {
        const consoleDiv = document.getElementById('console');
        const entry = document.createElement('div');
        entry.className = 'console-entry ' + type;
        entry.innerText = `[${new Date().toLocaleTimeString()}] ${text}`;
        consoleDiv.appendChild(entry);
        consoleDiv.scrollTop = consoleDiv.scrollHeight;
    }

    document.getElementById('add-account-form').onsubmit = async (e) => {
        e.preventDefault();
        const phone = document.getElementById('phone-input').value.trim();
        const apiId = document.getElementById('api-id-input').value.trim();
        const apiHash = document.getElementById('api-hash-input').value.trim();
        if(!phone || !apiId || !apiHash) return;
        
        const btn = document.getElementById('add-acc-btn');
        btn.innerText = 'PROCESSING...';
        btn.disabled = true;

        try {
            let res = await fetch('/tg/send_code', {
                method: 'POST',
                headers: {'Content-Type': 'application/x-www-form-urlencoded'},
                body: `phone=${encodeURIComponent(phone)}&api_id=${encodeURIComponent(apiId)}&api_hash=${encodeURIComponent(apiHash)}`
            });
            let data = await res.json();
            
            if (data.status === 'authorized') {
                alert('Account already exists!');
                location.reload();
            } else if (data.status === 'sent') {
                document.getElementById('verify-phone').value = phone;
                document.getElementById('verify-hash').value = data.hash;
                document.getElementById('verify-api-id').value = apiId;
                document.getElementById('verify-api-hash').value = apiHash;
                document.getElementById('verify-phone-display').innerText = phone;
                document.getElementById('verify-code').value = '';
                document.getElementById('verify-password').value = '';
                document.getElementById('password-section').style.display = 'none';
                document.getElementById('verify-modal').style.display = 'flex';
            } else {
                alert('Error: ' + data.error);
            }
        } catch (err) {
            alert('Connection error');
        }
        btn.innerText = '➕ ADD ACCOUNT';
        btn.disabled = false;
    };

    document.getElementById('cancel-verify-btn').onclick = () => {
        document.getElementById('verify-modal').style.display = 'none';
    };

    document.getElementById('verify-btn').onclick = async () => {
        const phone = document.getElementById('verify-phone').value;
        const hash = document.getElementById('verify-hash').value;
        const apiId = document.getElementById('verify-api-id').value;
        const apiHash = document.getElementById('verify-api-hash').value;
        const code = document.getElementById('verify-code').value.trim();
        const password = document.getElementById('verify-password').value.trim();
        
        if(!code) { alert('Enter code!'); return; }
        
        const btn = document.getElementById('verify-btn');
        btn.innerText = 'VERIFYING...';
        btn.disabled = true;
        
        try {
            let res = await fetch('/tg/verify_code', {
                method: 'POST',
                headers: {'Content-Type': 'application/x-www-form-urlencoded'},
                body: `phone=${encodeURIComponent(phone)}&hash=${encodeURIComponent(hash)}&code=${encodeURIComponent(code)}&password=${encodeURIComponent(password)}&api_id=${encodeURIComponent(apiId)}&api_hash=${encodeURIComponent(apiHash)}`
            });
            let data = await res.json();
            
            if (data.success) {
                alert('Account added: ' + data.first_name);
                location.reload();
            } else if (data.error === 'password_needed') {
                document.getElementById('password-section').style.display = 'block';
                document.getElementById('verify-code').disabled = true;
                btn.innerText = 'VERIFY 2FA';
                btn.disabled = false;
            } else {
                alert('Error: ' + data.error);
            }
        } catch (err) {
            alert('Connection error');
        }
        btn.innerText = 'VERIFY';
        btn.disabled = false;
    };

    document.getElementById('select-all').onclick = () => {
        document.querySelectorAll('.account-check').forEach(cb => cb.checked = true);
    };
    document.getElementById('deselect-all').onclick = () => {
        document.querySelectorAll('.account-check').forEach(cb => cb.checked = false);
    };

    document.getElementById('report-form').onsubmit = async (e) => {
        e.preventDefault();
        if (attackActive) return;
        
        let selected = [];
        document.querySelectorAll('.account-check:checked').forEach(cb => selected.push(cb.value));
        
        if (selected.length === 0) {
            addConsoleMessage('failed', '❌ No accounts selected');
            return;
        }
        const target = document.getElementById('target').value.trim().replace('@', '');
        if (!target) {
            addConsoleMessage('failed', '❌ Target required');
            return;
        }
        
        const reportType = document.querySelector('input[name="report-type"]:checked').value;
        let messageId = null;
        if (reportType === 'message') {
            messageId = document.getElementById('message-id').value.trim();
            if (!messageId) {
                addConsoleMessage('failed', '❌ Message ID required');
                return;
            }
            messageId = parseInt(messageId);
            if (isNaN(messageId)) {
                addConsoleMessage('failed', '❌ Invalid Message ID');
                return;
            }
        }
        
        const reason = document.getElementById('reason').value;
        const reportMessage = document.getElementById('report-message').value;
        const count = parseInt(document.getElementById('count').value) || 0;
        const delay = parseFloat(document.getElementById('delay').value) || 1.0;

        attackActive = true;
        document.getElementById('start-btn').disabled = true;
        document.getElementById('stop-btn').disabled = false;

        const reportTypeText = reportType === 'message' ? `MESSAGE ID: ${messageId}` : 'FULL CHANNEL/GROUP';
        addConsoleMessage('info', `⚡ ATTACK STARTED on @${target} (${reportTypeText}) with ${selected.length} accounts`);

        if (eventSource) eventSource.close();

        const url = `/attack_stream?target=${encodeURIComponent(target)}&report_type=${reportType}&message_id=${messageId || ''}&reason=${reason}&count=${count}&delay=${delay}&message=${encodeURIComponent(reportMessage)}&accounts=${encodeURIComponent(JSON.stringify(selected))}`;
        
        eventSource = new EventSource(url);
        
        eventSource.onmessage = (event) => {
            const data = JSON.parse(event.data);
            if (data.type === 'log') {
                addConsoleMessage(data.status, data.message);
            } else if (data.type === 'end') {
                addConsoleMessage('info', '🏁 ATTACK FINISHED');
                resetAttackState();
            }
        };
        eventSource.onerror = () => {
            addConsoleMessage('failed', '❌ Connection lost');
            resetAttackState();
        };
    };

    document.getElementById('stop-btn').onclick = () => {
        addConsoleMessage('info', '🛑 ATTACK STOPPED');
        resetAttackState();
    };

    function resetAttackState() {
        if (eventSource) eventSource.close();
        eventSource = null;
        attackActive = false;
        document.getElementById('start-btn').disabled = false;
        document.getElementById('stop-btn').disabled = true;
    }
</script>
</body>
</html>
"""

# ================== قالب لوحة الإدارة ==================
ADMIN_TEMPLATE = """
<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>AFROTO | ADMIN PANEL</title>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Cairo:wght@400;700;900&display=swap');
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            background: #0a0505;
            font-family: 'Cairo', monospace;
            padding: 20px;
        }
        .container { max-width: 1300px; margin: auto; }
        .header {
            background: linear-gradient(135deg, #1a0505, #0a0202);
            border-bottom: 3px solid #ff0000;
            padding: 20px 30px;
            margin-bottom: 25px;
            border-radius: 15px;
        }
        h1 { color: #ff3333; font-size: 32px; }
        .card {
            background: rgba(15, 10, 15, 0.95);
            border-radius: 15px;
            padding: 25px;
            margin-bottom: 25px;
            border: 1px solid #ff3333;
        }
        .card h2 { color: #ff6666; margin-bottom: 20px; border-right: 3px solid #ff0000; padding-right: 15px; }
        table { width: 100%; border-collapse: collapse; }
        th { background: #1a0f0f; color: #ff8888; padding: 12px; text-align: right; }
        td { padding: 10px 12px; border-bottom: 1px solid #2a1515; color: #ccc; }
        .badge { padding: 4px 12px; border-radius: 20px; font-size: 11px; font-weight: bold; }
        .badge-super { background: #ff0000; color: white; }
        .badge-admin { background: #ff6600; color: white; }
        .badge-user { background: #00ff41; color: black; }
        .badge-active { background: #00aa33; color: white; }
        .badge-inactive { background: #cc0000; color: white; }
        button, .btn { padding: 8px 16px; border: none; border-radius: 6px; cursor: pointer; font-weight: bold; margin: 2px; }
        .btn-red { background: #ff0000; color: white; }
        .btn-orange { background: #ff6600; color: white; }
        .btn-gray { background: #333; color: white; }
        .stats { display: flex; gap: 20px; margin-bottom: 25px; flex-wrap: wrap; }
        .stat-box { background: #1a0f0f; padding: 20px; border-radius: 10px; text-align: center; flex: 1; border: 1px solid #ff3333; }
        .stat-num { font-size: 32px; font-weight: bold; color: #ff3333; }
        .modal {
            display: none;
            position: fixed;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            background: rgba(0,0,0,0.9);
            z-index: 10000;
            justify-content: center;
            align-items: center;
        }
        .modal-content {
            background: #1a0f0f;
            padding: 30px;
            border-radius: 15px;
            border: 2px solid #ff0000;
            width: 400px;
        }
        input, select {
            width: 100%;
            padding: 10px;
            margin: 8px 0;
            background: #0a0505;
            border: 1px solid #ff3333;
            color: #00ff41;
            border-radius: 6px;
        }
        .flash { padding: 12px; border-radius: 8px; margin-bottom: 20px; }
        .flash-ok { background: #00aa3322; border: 1px solid #00ff41; color: #00ff41; }
        .flash-err { background: #ff000022; border: 1px solid #ff0000; color: #ff6666; }
    </style>
</head>
<body>
<div class="container">
    <div class="header">
        <div style="display:flex;justify-content:space-between;align-items:center;">
            <h1>🛡️ AFROTO ADMIN</h1>
            <div><a href="/" style="color:#ff6666; margin-left:15px;">← BACK</a><a href="/logout" style="color:#ff0000;"> EXIT</a></div>
        </div>
    </div>

    {% if flash_msg %}
    <div class="flash {% if flash_ok %}flash-ok{% else %}flash-err{% endif %}">{{ flash_msg }}</div>
    {% endif %}

    <div class="stats">
        <div class="stat-box"><div class="stat-num">{{ stats.total_users }}</div><div>USERS</div></div>
        <div class="stat-box"><div class="stat-num">{{ stats.admins }}</div><div>ADMINS</div></div>
        <div class="stat-box"><div class="stat-num">{{ stats.active_users }}</div><div>ACTIVE</div></div>
        <div class="stat-box"><div class="stat-num">{{ stats.total_accounts }}</div><div>TG ACCOUNTS</div></div>
    </div>

    <div class="card">
        <div style="display:flex;justify-content:space-between;margin-bottom:20px;">
            <h2>👥 USERS</h2>
            <button class="btn-red" onclick="document.getElementById('create-modal').style.display='flex'">+ ADD USER</button>
        </div>
        <table>
            <thead><tr><th>ID</th><th>USERNAME</th><th>ROLE</th><th>STATUS</th><th>TG ACC</th><th>CREATED BY</th><th>ACTIONS</th></tr></thead>
            <tbody>
            {% for u in users %}
            <tr>
                <td>{{ u.id }}</td>
                <td><strong>{{ u.username }}</strong></td>
                <td>{% if u.role == 'superadmin' %}<span class="badge badge-super">SUPERADMIN</span>{% elif u.role == 'admin' %}<span class="badge badge-admin">ADMIN</span>{% else %}<span class="badge badge-user">USER</span>{% endif %}</td>
                <td>{% if u.is_active %}<span class="badge badge-active">ACTIVE</span>{% else %}<span class="badge badge-inactive">BANNED</span>{% endif %}</td>
                <td>{{ u.acc_count }}</td>
                <td>{{ u.created_by }}</td>
                <td>
                    {% if u.role != 'superadmin' %}
                    <button class="btn-orange" onclick="openPwModal({{ u.id }}, '{{ u.username }}')">🔑</button>
                    <form method="post" action="/admin/toggle/{{ u.id }}" style="display:inline;" onsubmit="return confirm('Toggle status?')">
                        <button class="btn-gray">{% if u.is_active %}🔒{% else %}✅{% endif %}</button>
                    </form>
                    <form method="post" action="/admin/delete/{{ u.id }}" style="display:inline;" onsubmit="return confirm('DELETE USER? IRREVERSIBLE!')">
                        <button class="btn-red">🗑️</button>
                    </form>
                    {% else %}
                    <span style="color:#555;">PROTECTED</span>
                    {% endif %}
                </td>
            </tr>
            {% endfor %}
            </tbody>
        </table>
    </div>

    <div class="card">
        <h2>📱 TELEGRAM ACCOUNTS</h2>
        <table>
            <thead><tr><th>ID</th><th>PHONE</th><th>NAME</th><th>USERNAME</th><th>OWNER</th><th>ACTION</th></tr></thead>
            <tbody>
            {% for a in all_accounts %}
            <tr>
                <td>{{ a.id }}</td>
                <td dir="ltr">{{ a.phone }}</td>
                <td>{{ a.first_name }}</td>
                <td>{{ a.username }}</td>
                <td>{{ a.owner }}</td>
                <td><form method="post" action="/admin/delete_account/{{ a.id }}" onsubmit="return confirm('Delete account?')"><button class="btn-red btn-sm">DELETE</button></form></td>
            </tr>
            {% endfor %}
            </tbody>
        </table>
    </div>
</div>

<div id="create-modal" class="modal">
    <div class="modal-content">
        <h3 style="color:#ff3333;">ADD USER</h3>
        <form method="post" action="/admin/create_user">
            <input type="text" name="username" placeholder="USERNAME" required>
            <input type="password" name="password" placeholder="PASSWORD" required>
            <select name="role"><option value="user">USER</option>{% if current_role == 'superadmin' %}<option value="admin">ADMIN</option>{% endif %}</select>
            <div style="display:flex;gap:10px;margin-top:20px;">
                <button type="submit" class="btn-red">CREATE</button>
                <button type="button" onclick="document.getElementById('create-modal').style.display='none'" class="btn-gray">CANCEL</button>
            </div>
        </form>
    </div>
</div>

<div id="pw-modal" class="modal">
    <div class="modal-content">
        <h3 style="color:#ff6600;">CHANGE PASSWORD</h3>
        <p id="pw-user-label" style="color:#aaa;"></p>
        <form method="post" id="pw-form" action="">
            <input type="password" name="new_password" placeholder="NEW PASSWORD" required>
            <div style="display:flex;gap:10px;margin-top:20px;">
                <button type="submit" class="btn-orange">CHANGE</button>
                <button type="button" onclick="document.getElementById('pw-modal').style.display='none'" class="btn-gray">CANCEL</button>
            </div>
        </form>
    </div>
</div>

<script>
function openPwModal(uid, username) {
    document.getElementById('pw-user-label').innerText = 'User: ' + username;
    document.getElementById('pw-form').action = '/admin/change_password/' + uid;
    document.getElementById('pw-modal').style.display = 'flex';
}
</script>
</body>
</html>
"""

# ================== مسارات Flask ==================
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user = get_user_by_username(username)
        if user and user['is_active']:
            expected = _hash_pw(password, user['salt'])
            if expected == user['password_hash']:
                session['user_id'] = user['id']
                session['username'] = user['username']
                session['role'] = user['role']
                return redirect(url_for('dashboard'))
        return render_template_string(LOGIN_TEMPLATE, error="INVALID CREDENTIALS")
    return render_template_string(LOGIN_TEMPLATE, error=None)

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/')
@login_required
def dashboard():
    uid = session['user_id']
    role = session['role']
    if role in ('admin', 'superadmin'):
        accounts = get_accounts()
    else:
        accounts = get_accounts(owner_user_id=uid)
    return render_template_string(DASHBOARD_TEMPLATE, accounts=accounts,
                                  current_user=session['username'], role=role)

@app.route('/admin')
@admin_required
def admin_panel():
    users = get_all_users()
    all_accounts = get_all_accounts_with_owners()
    stats = {
        'total_users': len(users),
        'admins': sum(1 for u in users if u['role'] in ('admin', 'superadmin')),
        'active_users': sum(1 for u in users if u['is_active']),
        'total_accounts': len(all_accounts),
    }
    return render_template_string(ADMIN_TEMPLATE, users=users, all_accounts=all_accounts,
                                  stats=stats, current_role=session['role'],
                                  flash_msg=session.pop('flash_msg', None),
                                  flash_ok=session.pop('flash_ok', True))

@app.route('/admin/create_user', methods=['POST'])
@admin_required
def admin_create_user():
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')
    role = request.form.get('role', 'user')
    if session['role'] != 'superadmin' and role == 'admin':
        role = 'user'
    if not username or not password:
        session['flash_msg'] = 'Fill all fields'
        session['flash_ok'] = False
        return redirect(url_for('admin_panel'))
    try:
        create_user(username, password, role, session['user_id'])
        session['flash_msg'] = f'User {username} created'
        session['flash_ok'] = True
    except Exception as e:
        session['flash_msg'] = f'Error: {str(e)}'
        session['flash_ok'] = False
    return redirect(url_for('admin_panel'))

@app.route('/admin/delete/<int:uid>', methods=['POST'])
@admin_required
def admin_delete_user(uid):
    target = get_user_by_id(uid)
    if not target or target['role'] == 'superadmin':
        session['flash_msg'] = 'Cannot delete this user'
        session['flash_ok'] = False
        return redirect(url_for('admin_panel'))
    delete_user(uid)
    session['flash_msg'] = f'User {target["username"]} deleted'
    session['flash_ok'] = True
    return redirect(url_for('admin_panel'))

@app.route('/admin/toggle/<int:uid>', methods=['POST'])
@admin_required
def admin_toggle_user(uid):
    target = get_user_by_id(uid)
    if target and target['role'] != 'superadmin':
        toggle_user_active(uid)
    return redirect(url_for('admin_panel'))

@app.route('/admin/change_password/<int:uid>', methods=['POST'])
@admin_required
def admin_change_password(uid):
    target = get_user_by_id(uid)
    if not target or target['role'] == 'superadmin':
        session['flash_msg'] = 'Cannot change password'
        session['flash_ok'] = False
        return redirect(url_for('admin_panel'))
    new_pw = request.form.get('new_password', '')
    if not new_pw:
        session['flash_msg'] = 'Password empty'
        session['flash_ok'] = False
        return redirect(url_for('admin_panel'))
    change_user_password(uid, new_pw)
    session['flash_msg'] = f'Password changed for {target["username"]}'
    session['flash_ok'] = True
    return redirect(url_for('admin_panel'))

@app.route('/admin/delete_account/<int:acc_id>', methods=['POST'])
@admin_required
def admin_delete_account(acc_id):
    delete_account(acc_id)
    session['flash_msg'] = 'Account deleted'
    session['flash_ok'] = True
    return redirect(url_for('admin_panel'))

@app.route('/tg/send_code', methods=['POST'])
@login_required
def api_send_code():
    phone = request.form.get('phone')
    api_id = request.form.get('api_id')
    api_hash = request.form.get('api_hash')
    if not phone or not api_id or not api_hash:
        return jsonify({'status': 'error', 'error': 'Phone, API ID and API Hash are required'})
    try:
        status, hash_val = send_code_sync(phone, int(api_id), api_hash)
        if status == "authorized":
            me = get_me_sync(phone, int(api_id), api_hash)
            save_account_to_db(phone, me['first_name'], me['username'], int(api_id), api_hash,
                               owner_user_id=session['user_id'])
            return jsonify({'status': 'authorized'})
        else:
            return jsonify({'status': 'sent', 'hash': hash_val})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)})

@app.route('/tg/verify_code', methods=['POST'])
@login_required
def api_verify_code():
    phone = request.form.get('phone')
    hash_val = request.form.get('hash')
    code = request.form.get('code')
    password = request.form.get('password')
    api_id = request.form.get('api_id')
    api_hash = request.form.get('api_hash')
    try:
        success, result = verify_code_sync(phone, code, hash_val, int(api_id), api_hash, password)
        if success:
            save_account_to_db(phone, result['first_name'], result['username'], int(api_id), api_hash,
                               owner_user_id=session['user_id'])
            return jsonify({'success': True, 'first_name': result['first_name']})
        else:
            return jsonify({'success': False, 'error': result})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/attack_stream')
@login_required
def attack_stream():
    target = request.args.get('target')
    report_type = request.args.get('report_type', 'peer')
    message_id_str = request.args.get('message_id', '')
    reason = request.args.get('reason')
    count = int(request.args.get('count', 1))
    delay = float(request.args.get('delay', 1.0))
    report_message = request.args.get('message', '')
    accounts_json = request.args.get('accounts')
    if not accounts_json:
        return "No accounts", 400
    try:
        account_ids = json.loads(accounts_json)
    except Exception:
        return "Invalid accounts", 400
    selected_accounts = []
    for acc_id in account_ids:
        acc = get_account_by_id(int(acc_id))
        if acc:
            selected_accounts.append(acc)
    if not selected_accounts:
        return "No valid accounts", 400
    message_id = None
    if report_type == 'message' and message_id_str:
        try:
            message_id = int(message_id_str)
        except ValueError:
            return "Invalid message ID", 400

    def generate():
        status_queue = start_mass_report(selected_accounts, target, message_id, report_type,
                                         reason, count, delay, report_message)
        while True:
            msg = status_queue.get()
            if msg is None:
                yield f"data: {json.dumps({'type': 'end'})}\n\n"
                break
            if msg['status'] == 'success':
                display, log_type = f"✅ {msg['phone']}: {msg['message']}", 'success'
            elif msg['status'] == 'failed':
                display, log_type = f"❌ {msg['phone']}: {msg['message']}", 'failed'
            elif msg['status'] == 'flood':
                display, log_type = f"⏳ {msg['phone']}: {msg['message']}", 'flood'
            else:
                display, log_type = f"⚠️ {msg['phone']}: {msg['message']}", 'failed'
            yield f"data: {json.dumps({'type': 'log', 'status': log_type, 'message': display})}\n\n"
            time.sleep(0.05)
    return Response(generate(), mimetype='text/event-stream')

# ================== التشغيل ==================
if __name__ == '__main__':
    if not os.path.exists('sessions'):
        os.makedirs('sessions')
    print("""
    ╔══════════════════════════════════════════════════════════╗
    ║                                                          ║
    ║     █████╗ ███████╗██████╗  ██████╗ ████████╗ ██████╗    ║
    ║    ██╔══██╗██╔════╝██╔══██╗██╔═══██╗╚══██╔══╝██╔═══██╗   ║
    ║    ███████║█████╗  ██████╔╝██║   ██║   ██║   ██║   ██║   ║
    ║    ██╔══██║██╔══╝  ██╔══██╗██║   ██║   ██║   ██║   ██║   ║
    ║    ██║  ██║██║     ██║  ██║╚██████╔╝   ██║   ╚██████╔╝   ║
    ║    ╚═╝  ╚═╝╚═╝     ╚═╝  ╚═╝ ╚═════╝    ╚═╝    ╚═════╝    ║
    ║                                                          ║
    ║         AFROTO - MASS REPORT SYSTEM v2.0                 ║
    ║                                                          ║
    ║     [✓] Server running on http://0.0.0.0:8000           ║
    ║     [✓] Login: afroto / afroto66                        ║
    ║     [✓] Status: READY FOR OPERATION                     ║
    ║                                                          ║
    ╚══════════════════════════════════════════════════════════╝
    """)
port = int(os.environ.get('PORT', 8000))
app.run(host='0.0.0.0', port=port, debug=False, threaded=True)