import os
import random
import re 
import secrets
from datetime import datetime, timedelta, timezone
from flask import Blueprint, request, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from flask_jwt_extended import create_access_token
from models import db, User, APIKey, OTPSession
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests

import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

auth_bp = Blueprint('auth', __name__)

def generate_secure_api_key():
    """Generates a secure, 64-character random token for B2B API access."""
    return f"ak_{secrets.token_hex(30)}"

def generate_otp():
    """Generates a 6-digit numeric OTP."""
    return str(random.randint(100000, 999999))

# In auth_routes.py

def send_magic_email(email, reveal_token):
    # FORCE the live domain to prevent localhost links from breaking mobile buttons
    frontend_url = os.getenv('FRONTEND_URL', 'https://criss-ai.online')
    magic_link = f"{frontend_url}/reveal-otp?token={reveal_token}"
    
    smtp_server = os.getenv('SMTP_SERVER', 'smtp.gmail.com')
    smtp_port = int(os.getenv('SMTP_PORT', 587))
    smtp_user = os.getenv('SMTP_USER')
    smtp_password = os.getenv('SMTP_PASSWORD')
    
    if not smtp_user or not smtp_password:
        print(f"⚠️ SMTP Missing. Local Link: {magic_link}")
        return

    # 1. Structure the multi-part container
    msg = MIMEMultipart("alternative")
    msg["Subject"] = "Your CRISS AI Verification Code"
    msg["From"] = f"CRISS AI <{smtp_user}>"
    msg["To"] = email

    # 2. Add Plain Text Fallback (CRUCIAL for bypassing Spam filters)
    text_content = f"Please verify your CRISS AI account by clicking this link: {magic_link}"
    msg.attach(MIMEText(text_content, "plain"))

    # 3. Bulletproof Mobile-Friendly HTML
    html_content = f"""
    <html>
      <body style="font-family: Arial, sans-serif; background-color: #0B0B12; color: #F5F3EE; padding: 20px; text-align: center;">
        <div style="max-width: 500px; margin: 0 auto; background-color: #14141E; padding: 30px; border-radius: 10px; border: 1px solid #2A2A35;">
          <h2 style="color: #C9A570; margin-bottom: 20px;">CRISS AI</h2>
          <p style="font-size: 15px; color: #DDDDDD; margin-bottom: 30px;">
            Click the button below to verify your account and authorize this session.
          </p>
          
          <a href="{magic_link}" style="background-color: #C9A570; color: #0B0B12; padding: 14px 28px; text-decoration: none; border-radius: 6px; font-weight: bold; display: inline-block; font-size: 16px;">
            Verify Account
          </a>
          
          <hr style="border: 0; border-top: 1px solid #2A2A35; margin: 30px 0;" />
          
          <p style="font-size: 12px; color: #888888;">If the button doesn't work on your mobile device, copy and paste this secure link into your browser:</p>
          <p style="font-size: 12px; color: #C9A570; word-break: break-all;">{magic_link}</p>
        </div>
      </body>
    </html>
    """
    msg.attach(MIMEText(html_content, "html"))

    try:
        server = smtplib.SMTP(smtp_server, smtp_port)
        server.starttls()
        server.login(smtp_user, smtp_password)
        server.sendmail(smtp_user, email, msg.as_string())
        server.quit()
        print(f"🚀 Verification email successfully sent to {email}")
    except Exception as e:
        print(f"❌ SMTP Error: {str(e)}")

@auth_bp.route('/api/register', methods=['POST'])
def register():
    data = request.json
    email = data.get('email')
    
    # 1. Smart Email Syntax Reader
    if not email:
        return jsonify({"error": "Email is required"}), 400
        
    email_regex = r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$"
    if not re.match(email_regex, email):
        return jsonify({"error": "Invalid email syntax. Please enter a valid work email."}), 400
        
    user = User.query.filter_by(email=email).first()
    
    if user:
        if user.is_verified:
            return jsonify({"error": "Email already registered. Please log in."}), 409
        else:
            # Wipe any old dead OTPs for a clean slate
            OTPSession.query.filter_by(email=email).delete()
    else:
        
        random_hidden_pw = generate_password_hash(secrets.token_urlsafe(32))
        user = User(email=email, password_hash=random_hidden_pw, is_verified=False)
        db.session.add(user)
        db.session.flush() 
        
        # Auto-generate their first API Key
        new_api_key = APIKey(key_value=generate_secure_api_key(), user_id=user.id)
        db.session.add(new_api_key)
        
    # Generate fresh OTP Session
    otp = generate_otp()
    reveal_token = secrets.token_hex(32)
    expiry = datetime.now(timezone.utc) + timedelta(minutes=5)
    
    otp_session = OTPSession(email=email, otp_code=otp, reveal_token=reveal_token, expires_at=expiry)
    db.session.add(otp_session)
    db.session.commit()
    
    # Send Email
    send_magic_email(email, reveal_token)
    
    return jsonify({"message": "Registration initiated. Please check your email for the OTP."}), 201

@auth_bp.route('/api/login', methods=['POST'])
def login():
    data = request.json
    email = data.get('email')
    
    # 1. Smart Email Syntax Reader
    if not email:
        return jsonify({"error": "Email is required"}), 400
        
    email_regex = r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$"
    if not re.match(email_regex, email):
        return jsonify({"error": "Invalid email syntax. Please enter a valid email."}), 400
    
    user = User.query.filter_by(email=email).first()
    if not user:
        return jsonify({"error": "Account not found. Please sign up."}), 404
        
    # Generate OTP Session (Passwordless)
    otp = generate_otp()
    reveal_token = secrets.token_hex(32)
    expiry = datetime.now(timezone.utc) + timedelta(minutes=5)
    
    # Clear any old unused OTPs for this email to prevent spam
    OTPSession.query.filter_by(email=email).delete()
    
    otp_session = OTPSession(email=email, otp_code=otp, reveal_token=reveal_token, expires_at=expiry)
    db.session.add(otp_session)
    db.session.commit()
    
    send_magic_email(email, reveal_token)
    
    return jsonify({"message": "Magic link sent to your email."}), 200

@auth_bp.route('/api/reveal-otp', methods=['GET'])
def reveal_otp():
    """This route is called by your Next.js Premium Reveal page."""
    token = request.args.get('token')
    if not token:
        return jsonify({"error": "Missing token"}), 400
        
    otp_session = OTPSession.query.filter_by(reveal_token=token).first()
    
    if not otp_session:
        return jsonify({"error": "Invalid or expired link"}), 404
        
    if otp_session.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
        db.session.delete(otp_session)
        db.session.commit()
        return jsonify({"error": "This link has expired"}), 400
        
    return jsonify({"otp_code": otp_session.otp_code}), 200

@auth_bp.route('/api/verify-otp', methods=['POST'])
def verify_otp():
    """This route finalizes the login/signup and issues the 1-year JWT."""
    data = request.json
    email = data.get('email')
    otp_submitted = data.get('otp')
    
    otp_session = OTPSession.query.filter_by(email=email, otp_code=otp_submitted).first()
    
    if not otp_session:
        return jsonify({"error": "Invalid OTP"}), 401
        
    if otp_session.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
        db.session.delete(otp_session)
        db.session.commit()
        return jsonify({"error": "OTP has expired. Please request a new one."}), 401
        
    user = User.query.filter_by(email=email).first()
    
    # Mark user as verified if this is their first time signing up
    if not user.is_verified:
        user.is_verified = True
        
    # Destroy the OTP so it can never be used again
    db.session.delete(otp_session)
    db.session.commit()
    
    # Issue a 1-Year JWT Token so they "never log out"
    access_token = create_access_token(identity=user.id,additional_claims={"email": user.email}, expires_delta=timedelta(days=365))
    api_key = APIKey.query.filter_by(user_id=user.id, is_active=True).first()
    
    return jsonify({
        "message": "Authentication successful",
        "access_token": access_token,
        "tier": user.tier,
        "api_key": api_key.key_value if api_key else None
    }), 200

# ==========================================
# GOOGLE OAUTH (Remains Unchanged)
# ==========================================
GOOGLE_CLIENT_ID = os.getenv('GOOGLE_CLIENT_ID')

@auth_bp.route('/api/auth/google', methods=['POST'])
def google_auth():
    data = request.json
    token = data.get('credential')
    
    if not token:
        return jsonify({"error": "No Google token provided"}), 400
        
    try:
        idinfo = id_token.verify_oauth2_token(token, google_requests.Request(), GOOGLE_CLIENT_ID)
        email = idinfo['email']
        
        user = User.query.filter_by(email=email).first()
        
        if not user:
            random_pw = generate_password_hash(secrets.token_urlsafe(20))
            user = User(email=email, password_hash=random_pw, is_verified=True) # Google users are pre-verified
            db.session.add(user)
            db.session.flush()
            
            new_api_key = APIKey(key_value=generate_secure_api_key(), user_id=user.id)
            db.session.add(new_api_key)
            db.session.commit()
            
        # 1-Year Session for Google Auth too
        access_token = create_access_token(identity=user.id, additional_claims={"email": user.email},expires_delta=timedelta(days=365))
        api_key = APIKey.query.filter_by(user_id=user.id, is_active=True).first()
        
        return jsonify({
            "access_token": access_token,
            "tier": user.tier,
            "api_key": api_key.key_value if api_key else None
        }), 200
        
    except ValueError:
        return jsonify({"error": "Invalid Google authentication token"}), 401