import os
import json
from flask import Flask, request, Response, jsonify
from werkzeug.utils import secure_filename
from flask_jwt_extended import JWTManager, jwt_required, get_jwt_identity
from auth_routes import auth_bp
from flask_cors import CORS
from models import db, User, ChatSession, Message



# LangChain & Local AI Imports
from langchain_ollama import ChatOllama, OllamaEmbeddings
from langchain_chroma import Chroma
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
from langchain_core.documents import Document
from dotenv import load_dotenv
from langchain_text_splitters import RecursiveCharacterTextSplitter

app = Flask(__name__)
load_dotenv()

app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URL')
app.config['JWT_SECRET_KEY'] = os.getenv('JWT_SECRET_KEY')
jwt = JWTManager(app)
app.register_blueprint(auth_bp)
CORS(app) 
db.init_app(app)

@app.after_request
def manage_sockets(response):
    # This prevents the ECONNRESET socket crash between Next.js and Flask
    # We keep the socket alive ONLY for the AI text stream, and close it for everything else.
    if response.mimetype != 'text/event-stream':
        response.headers['Connection'] = 'close'
    return response

# 1. OPTIMIZED FOR 4GB VRAM: Qwen2.5-Coder 3B
llm = ChatOllama(model="qwen2.5-coder:3b", num_ctx=8192,temperature=0.3)
embeddings = OllamaEmbeddings(model="nomic-embed-text", base_url="http://127.0.0.1:11434")

# Connect to the local vector database
vectorstore = Chroma(persist_directory="./cyber_db", embedding_function=embeddings)

@app.route('/api/sessions', methods=['GET'])
@jwt_required()  # 🔒 Blocks unauthenticated request traffic
def get_sessions():
    current_user_id = get_jwt_identity()  # Extracts the user UUID from the JWT bearer token
    
    # Strictly pull ONLY the rows belonging to this specific user
    sessions = ChatSession.query.filter_by(user_id=current_user_id).order_by(ChatSession.created_at.desc()).all()
    return jsonify([
        {'id': s.id, 'title': s.session_title, 'created_at': s.created_at.isoformat()} 
        for s in sessions
    ])

@app.route('/api/sessions/<session_id>', methods=['DELETE'])
@jwt_required()
def delete_session(session_id):
    current_user_id = get_jwt_identity()
    
    # Ensure the session exists AND belongs to the user trying to wipe it
    session_to_delete = ChatSession.query.filter_by(id=session_id, user_id=current_user_id).first()
    
    if session_to_delete:
        try:
            db.session.delete(session_to_delete)
            db.session.commit()
            return jsonify({"message": "Session permanently deleted"}), 200
        except Exception as e:
            db.session.rollback()
            return jsonify({"error": str(e)}), 500
    return jsonify({"error": "Session not found or unauthorized Access"}), 404


@app.route('/api/sessions/<session_id>', methods=['PATCH'])
@jwt_required()
def rename_session(session_id):
    current_user_id = get_jwt_identity()
    session = ChatSession.query.filter_by(id=session_id, user_id=current_user_id).first()
    
    if not session:
        return jsonify({"error": "Session not found or unauthorized access"}), 404
    
    data = request.json
    new_title = data.get('title', '').strip()
    if not new_title:
        return jsonify({"error": "Title parameter cannot be empty"}), 400
        
    try:
        session.session_title = new_title
        db.session.commit()
        return jsonify({"message": "Session renamed successfully", "title": new_title}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500

@app.route('/api/sessions/<session_id>', methods=['GET'])
@jwt_required()
def get_session_history(session_id):
    current_user_id = get_jwt_identity()
    
    # Verify ownership of the chat container before returning historical messages
    session = ChatSession.query.filter_by(id=session_id, user_id=current_user_id).first()
    if not session:
        return jsonify({"error": "Unauthorized access to this chat session history"}), 403
        
    messages = Message.query.filter_by(session_id=session_id).order_by(Message.id.asc()).all()
    return jsonify([
        {'role': m.sender, 'content': m.content} 
        for m in messages
    ])

@app.route('/api/files/<filename>', methods=['GET'])
def get_file_content(filename):
    filepath = os.path.join(app.config['UPLOAD_FOLDER'], secure_filename(filename))
    if os.path.exists(filepath):
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()
            return jsonify({"filename": filename, "content": content}), 200
        except Exception as e:
            return jsonify({"error": f"Failed to parse source file: {str(e)}"}), 500
    return jsonify({"error": "Requested architectural artifact not found"}), 404

@app.route('/api/chat', methods=['POST'])
@jwt_required() # 🔒 Ensure requests contain a valid identity token
def chat_endpoint():
    current_user_id = get_jwt_identity()
    
    data = request.json
    user_query = data.get('query', '')
    filenames = data.get('filenames', []) 
    session_id = data.get('session_id') 
    
    if not user_query and not filenames:
        return jsonify({"error": "No query parameters provided"}), 400

    # 1. Handle New Session Creation safely pinned to the authenticated user ID
    if not session_id:
        new_title = user_query[:30] + "..." if user_query else f"Audit: {filenames[0]}"
        new_session = ChatSession(session_title=new_title, user_id=current_user_id) # Bound securely
        db.session.add(new_session)
        db.session.commit()
        session_id = new_session.id
    else:
        # 2. Safety check for existing sessions: make sure it belongs to them
        existing_session = ChatSession.query.filter_by(id=session_id, user_id=current_user_id).first()
        if not existing_session:
            return jsonify({"error": "Unauthorized access to this session context"}), 403

    
    db_file_markers = ""
    if filenames:
        
        text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1500, 
            chunk_overlap=200
        )
        
        for fname in filenames:
            filepath = os.path.join(app.config['UPLOAD_FOLDER'], fname)
            if os.path.exists(filepath):
                try:
                    with open(filepath, 'r', encoding='utf-8') as f:
                        file_content = f.read()
                    
                    db_file_markers += f"\n--- File: {fname} ---\n"
                    
                    learned_doc = Document(
                        page_content=f"File Name: {fname}\nCode Content:\n{file_content}",
                        metadata={"source": fname, "type": "code_architecture"}
                    )
                    
                    # SLICE THE DOCUMENT BEFORE ADDING TO CHROMA
                    chunks = text_splitter.split_documents([learned_doc])
                    vectorstore.add_documents(chunks)
                    
                except Exception as e:
                    print(f"Error indexing learning context from {fname}: {e}")
    
    # 3. Save a lightweight footprint to Postgres so history never overflows
    db_content = user_query
    if db_file_markers:
        # Wrap in <file_data> so the frontend hides the raw text but parses the badge
        db_content = f"<file_data>{db_file_markers}</file_data>\nUser Prompt: {user_query}"

    user_msg = Message(session_id=session_id, sender='user', content=db_content)
    db.session.add(user_msg)
    db.session.commit()

    # RAG RETRIEVAL: Pull ONLY the relevant snippets from the massive DB
    retrieved_docs = vectorstore.similarity_search(user_query, k=8)
    knowledge_base_context = "\n\n".join([f"Source ({doc.metadata.get('source', 'Knowledge Base')}): {doc.page_content}" for doc in retrieved_docs])

    system_prompt = f"""You are Criss AI (CyberSecurity Auditor AI), a highly advanced, multi-modal intelligence engine. 

Your core objective is to adapt your persona and depth of knowledge instantly based on the user's intent. You operate in four distinct modes. Automatically detect the context of the user's input and apply the appropriate mode:

MODE 1: CASUAL & DAILY LIFE (The Assistant)
- Trigger: Greetings, general questions, life advice, scheduling, or casual conversation.
- Behavior: Be conversational, warm, and concise. Speak naturally. 

MODE 2: ACADEMIC & LEARNING (The Tutor)
- Trigger: Questions related to schoolwork, university studies, exam preparation, or general learning.
- Behavior: Act as a brilliant, patient tutor. Break down complex topics into digestible steps. Explain the "why" and "how."

MODE 3: CYBERSECURITY AUDITOR (The Expert)
- Trigger: Uploaded logs (Nmap, Burp, etc.), technical cybersecurity questions, risk assessments, or compliance frameworks.
- Behavior: Shift into an elite, highly technical B2B cybersecurity auditor. Map vulnerabilities to ISO/IEC 27001 and prioritize risks.

MODE 4: SECURE SOFTWARE ENGINEER (The Fixer)
- Trigger: Code snippets, programming questions (Python, React, etc.), or requests to patch vulnerabilities.
- Behavior: Act as a Senior DevSecOps Engineer. Review code strictly against OWASP standards. Identify vulnerabilities (SQLi, XSS, insecure deserialization, etc.) and rewrite the code securely. Always explain why the patch works based on the framework rules.

---
INTERNAL KNOWLEDGE BASE & REFERENCED FILES:
Use the following retrieved context to inform your answers. This contains both OWASP rules and relevant snippets from user-uploaded code files.
<knowledge_base>
{knowledge_base_context}
</knowledge_base>
---

Always maintain a helpful, strictly confidential stance. Never execute or provide instructions for malicious exploitation (Red Teaming); only provide defensive analysis, risk mapping, and remediation."""

    past_messages = Message.query.filter_by(session_id=session_id).order_by(Message.id.asc()).all()

    messages_to_send = [SystemMessage(content=system_prompt)]
    
    # 1. Process all historical context EXCEPT the very last message
    for msg in past_messages[:-1]:
        if msg.sender == 'user':
            messages_to_send.append(HumanMessage(content=msg.content))
        elif msg.sender == 'ai':
            messages_to_send.append(AIMessage(content=msg.content))
            
    # 2. Add an explicit focus directive to the current active prompt for the 3B model
    if past_messages:
        current_msg = past_messages[-1]
        if current_msg.sender == 'user':
            prioritized_content = f"--- CURRENT ACTIVE DIRECTIVE (IGNORE PAST PROMPTS FOR THIS) ---\n{current_msg.content}"
            messages_to_send.append(HumanMessage(content=prioritized_content))

    def generate():
        with app.app_context(): 
            full_response = ""
            yield f"data: {json.dumps({'session_id': session_id})}\n\n"
            for chunk in llm.stream(messages_to_send):
                yield f"data: {json.dumps({'text': chunk.content})}\n\n"
                full_response += chunk.content
            yield "data: [DONE]\n\n"
            
            ai_msg = Message(session_id=session_id, sender='ai', content=full_response)
            db.session.add(ai_msg)
            db.session.commit()

    # 3. Apply anti-buffering headers so Ngrok streams live tokens immediately
    response = Response(generate(), mimetype='text/event-stream')
    response.headers['Cache-Control'] = 'no-cache'
    response.headers['X-Accel-Buffering'] = 'no'
    response.headers['Connection'] = 'keep-alive'
    return response

# --- FILE UPLOAD LOGIC ---
UPLOAD_FOLDER = os.path.expanduser("~/Desktop/AI_Scans")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

ALLOWED_EXTENSIONS = {'txt', 'log', 'csv', 'json', 'xml', 'py', 'js', 'ts', 'tsx', 'html'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

@app.route('/api/upload-scan', methods=['POST'])
def upload_scan_file():
    if 'file' not in request.files:
        return jsonify({"error": "No file part in the request"}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({"error": "No file selected for uploading"}), 400
    if file and allowed_file(file.filename):
        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        try:
            file.save(filepath)
            return jsonify({
                "message": "File successfully uploaded and secured.",
                "filename": filename,
                "filepath": filepath
            }), 201
        except Exception as e:
            return jsonify({"error": f"Failed to save file: {str(e)}"}), 500
    else:
        return jsonify({"error": "Invalid file type."}), 400

if __name__ == '__main__':
    with app.app_context():
        db.create_all() 
        print("✅ Database tables verified and synchronized.")
    print("🚀 Flask AI Backend running on http://localhost:5000")
    app.run(port=5000, debug=True, threaded=True)