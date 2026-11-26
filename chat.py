import os
import json
import re
import glob
from datetime import datetime
from langchain_chroma import Chroma
from langchain_ollama import ChatOllama, OllamaEmbeddings
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, messages_to_dict, messages_from_dict

SESSIONS_DIR = "./chat_sessions"
SCAN_DATA_DIR = "./scan_data"
os.makedirs(SESSIONS_DIR, exist_ok=True)
os.makedirs(SCAN_DATA_DIR, exist_ok=True)

embeddings = OllamaEmbeddings(model="nomic-embed-text")
vectorstore = Chroma(persist_directory="./cyber_db", embedding_function=embeddings)

llm = ChatOllama(model="gemma2:9b", num_ctx=8192)

def auto_export_report(response_text):
    has_exec_summary = "Executive Security Summary Report" in response_text
    has_sow = "Statement of Work" in response_text
    
    if has_exec_summary or has_sow:
        os.makedirs("./reports", exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"./reports/security_report_{timestamp}.md"
        try:
            with open(filename, "w", encoding="utf-8") as f:
                f.write(response_text)
            print(f"\n\n💾 \033[92m[AUTO-EXPORT SUCCESS]\033[0m Report automatically saved to: {filename}")
        except Exception as e:
            print(f"\n\n⚠️ [EXPORT ERROR] Failed to save report file: {e}")

def purify_query(raw_question):
    purifier_prompt = (
        f"Analyze the following user input and compress it into a highly effective, short cybersecurity search query "
        f"optimized for vector database retrieval (RAG). Extract only key technical tools, vulnerability types, "
        f"and compliance frameworks mentioned. Output ONLY the raw keywords separated by spaces. Do not write an explanation.\n\n"
        f"User input: {raw_question}"
    )
    try:
        purified_response = llm.invoke([HumanMessage(content=purifier_prompt)])
        clean_query = purified_response.content.strip().replace("\n", " ")
        return clean_query if clean_query else raw_question
    except:
        return raw_question

def read_local_scan_file(filename):
    filepath = os.path.join(SCAN_DATA_DIR, filename)
    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                return f.read()
        except Exception as e:
            return f"Error reading file: {str(e)}"
    return f"Error: File '{filename}' not found in {SCAN_DATA_DIR}"

def list_sessions():
    files = glob.glob(f"{SESSIONS_DIR}/*.json")
    return [os.path.basename(f) for f in files]

def load_session(filename):
    filepath = os.path.join(SESSIONS_DIR, filename)
    if os.path.exists(filepath):
        with open(filepath, "r") as f:
            return messages_from_dict(json.load(f))
    return []

def save_session(filename, history):
    filepath = os.path.join(SESSIONS_DIR, filename)
    with open(filepath, "w") as f:
        json.dump(messages_to_dict(history), f)

def get_new_session_name():
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"session_{timestamp}.json"

def ask_ai(question, history, filename):
    agent_decision_prompt = (
        f"You are a routing agent. Determine if the user is asking you to analyze or read a file located in the scan directory.\n"
        f"If they are asking you to read/analyze a file, reply with ONLY a JSON block like this: {{\"action\": \"read_file\", \"filename\": \"name_of_file.txt\"}}\n"
        f"If they are NOT asking to read a file, reply with the word: NO\n\n"
        f"User input: {question}"
    )
    
    try:
        decision_resp = llm.invoke([HumanMessage(content=agent_decision_prompt)]).content.strip()
        if "{" in decision_resp and "}" in decision_resp:
            json_str = decision_resp[decision_resp.find("{"):decision_resp.rfind("}")+1]
            data = json.loads(json_str)
            if data.get("action") == "read_file":
                fname = data.get("filename")
                print(f"🤖 \033[94m[AGENT ACTION]\033[0m AI decided it needs to read local file: {fname}")
                file_contents = read_local_scan_file(fname)
                question = f"Analyze these file contents from {fname}:\n\n{file_contents}\n\nUser original instruction: {question}"
    except:
        pass

    tool_names = ["amass","burpsuite","dnsenum2","ffuf","gobuster","masscan","netdiscover","nikto","nmap","recon-ng","sqlmap","harvester","wfuzz","wpscan"]
    general_keywords = ["how", "what", "tool", "command", "error", "code", "scan", "achieve", "goal", "cve", "2025", "2026", "iso", "nist", "soc"]
    
    technical_keywords = tool_names + general_keywords
    needs_rag = any(word in question.lower() for word in technical_keywords)

    context = ""
    if needs_rag:
        search_query = purify_query(question)
        docs = vectorstore.similarity_search(search_query, k=10)
        context = "\n\n".join([doc.page_content for doc in docs])
        context = f"\n\n--- OFFLINE THREAT INTEL & TOOL DOCUMENTATION CONTEXT ---\n{context}"

    anchor = history[0] 
    
    if len(history) > 15:
        recent_history = history[-15:]
    else:
        recent_history = history[1:]

    current_prompt = (
        f"{context}\n\n"
        f"Instruction: You are operating entirely OFFLINE. Use the threat intel context provided above "
        f"to answer the query. Do not say you lack access to real-time data; trust the context files.\n\n"
        f"User Query: {question}"
    )
    
    messages_to_send = [anchor] + recent_history + [HumanMessage(content=current_prompt)]

    print("\n--- Gemma's Answer ---\n")
    full_response = ""
    for chunk in llm.stream(messages_to_send):
        print(chunk.content, end="", flush=True)
        full_response += chunk.content
    print("\n")
    auto_export_report(full_response)

    history.append(HumanMessage(content=question))
    history.append(AIMessage(content=full_response))
    
    save_session(filename, history)
    
    return history

def main_menu():
    while True:
        print("\n🤖 Welcome to Cyber AI Auditor")
        print("---------------------------------")
        sessions = list_sessions()
        
        if not sessions:
            print("No active sessions found.")
        else:
            for i, s in enumerate(sessions):
                print(f"[{i+1}] {s}")
        
        print("\nOptions: [number] to load, 'new' to start, 'delete [number]', or 'quit'")
        choice = input("Command: ").strip().lower()

        if choice == 'quit':
            break
        elif choice == 'new':
            filename = get_new_session_name()
            anchor_msg = SystemMessage(content="You are an offline Cybersecurity AI Auditor helping Mohit build a B2B cybersecurity AI agency. Always remember this overarching goal.")
            history = [anchor_msg]
            save_session(filename, history)
            run_chat(filename, history)
        elif choice.startswith('delete'):
            try:
                idx = int(choice.split()[1]) - 1
                os.remove(os.path.join(SESSIONS_DIR, sessions[idx]))
                print("✅ Session deleted.")
            except:
                print("❌ Invalid command.")
        elif choice.isdigit():
            try:
                idx = int(choice) - 1
                filename = sessions[idx]
                history = load_session(filename)
                run_chat(filename, history)
            except:
                print("❌ Invalid session number.")

def run_chat(filename, history):
    print(f"\n🟢 Session Active: {filename} (Type '/exit' to return to menu)")
    while True:
        user_input = input("\nQuery: ")
        if user_input.lower() == '/exit':
            break
        history = ask_ai(user_input, history, filename)

if __name__ == "__main__":
    main_menu()