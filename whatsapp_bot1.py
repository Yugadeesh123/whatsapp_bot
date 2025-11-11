# app.py
import os
import json
import logging
from flask import Flask, request, jsonify
import requests
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)

VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN")
WHATSAPP_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN")
PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID")

GRAPH_URL = f"https://graph.facebook.com/v20.0/{PHONE_NUMBER_ID}/messages"

# Simple in-memory state for demo; replace with a DB (Redis/Postgres) in production
SESSION = {}  # { user_number: { stage: str, lead: {name,email,city,product}} }

# --- Webhook verification ---
@app.get("/webhook")
def verify():
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")

    if mode == "subscribe" and token == VERIFY_TOKEN:
        return challenge, 200
    return "Forbidden", 403

# --- Inbound messages handler ---
@app.post("/webhook")
def inbound():
    try:
        payload = request.get_json()
        entries = payload.get("entry", [])
        if not entries:
            return "ok", 200

        changes = entries[0].get("changes", [])
        if not changes:
            return "ok", 200

        value = changes[0].get("value", {})
        messages = value.get("messages", [])
        if not messages:
            return "ok", 200

        msg = messages[0]
        user_number = msg.get("from")
        text = (msg.get("text", {}) or {}).get("body", "").strip()

        reply = route_message(user_number, text)
        if reply:
            send_text(user_number, reply)
        return "ok", 200
    except Exception as e:
        logging.exception(f"Webhook error: {e}")
        return "ok", 200  # Always 200 to avoid retry storms

# --- Routing logic (banking products) ---
def route_message(user, text):
    t = (text or "").lower()

    # Init session
    if user not in SESSION:
        SESSION[user] = {"stage": "greet", "lead": {}}

    stage = SESSION[user]["stage"]
    lead = SESSION[user]["lead"]

    # Global commands
    if t in ["menu", "help"]:
        SESSION[user]["stage"] = "menu"
        return menu_text()

    if t in ["agent", "human", "support"]:
        SESSION[user]["stage"] = "handoff"
        return "Connecting you to an agent shortly. Please share your name to speed up the handoff."

    # Stages
    if stage == "greet":
        SESSION[user]["stage"] = "menu"
        return ("Vanakkam! Welcome to FinServe.\n"
                + menu_text())

    if stage == "menu":
        if "loan" in t:
            SESSION[user]["stage"] = "loan_select"
            return ("Which loan are you interested in?\n"
                    "- Home Loan\n- Personal Loan\n- Car Loan\n\nType one option.")
        if "card" in t or "credit" in t:
            SESSION[user]["stage"] = "card_select"
            return ("Choose a credit card:\n"
                    "- Cashback Card\n- Travel Rewards Card\n- Premium Card\n\nType one option.")
        if "account" in t or "savings" in t or "current" in t:
            SESSION[user]["stage"] = "account_select"
            return ("Choose account type:\n"
                    "- Savings Account\n- Salary Account\n- Current Account\n\nType one option.")
        return ("Please choose:\n- Loans\n- Credit Cards\n- Accounts\nType 'agent' for human support.")

    if stage == "loan_select":
        lead["product"] = t.title()
        SESSION[user]["stage"] = "collect_name"
        return "Great choice! Please share your full name."

    if stage == "card_select":
        lead["product"] = t.title()
        SESSION[user]["stage"] = "collect_name"
        return "Nice! Please share your full name."

    if stage == "account_select":
        lead["product"] = t.title()
        SESSION[user]["stage"] = "collect_name"
        return "Super! Please share your full name."

    if stage == "collect_name":
        lead["name"] = text.strip()
        SESSION[user]["stage"] = "collect_city"
        return "Thanks, {}. Which city are you in?".format(lead["name"])

    if stage == "collect_city":
        lead["city"] = text.strip()
        SESSION[user]["stage"] = "collect_email"
        return "Please share your email (for your approval copy)."

    if stage == "collect_email":
        if not is_valid_email(text):
            return "That doesn’t look like an email. Please re-enter (e.g., name@example.com)."
        lead["email"] = text.strip()
        SESSION[user]["stage"] = "confirm"
        return confirm_text(lead)

    if stage == "confirm":
        if t in ["yes", "y", "confirm"]:
            SESSION[user]["stage"] = "submitted"
            # TODO: Persist lead to DB/CRM and trigger a template message
            # send_template(user, template_name="lead_followup", components=...)
            return ("Your request is submitted. Our team will reach out within 24 hours.\n"
                    "You’ll receive a WhatsApp confirmation shortly.")
        if t in ["no", "n", "edit"]:
            SESSION[user]["stage"] = "collect_name"
            lead.clear()
            return "No problem. Let’s start again. Please share your full name."
        return "Please reply 'Yes' to submit, or 'No' to edit."

    # Fallback
    return "Type 'menu' to explore Loans, Credit Cards, or Accounts, or 'agent' for human support."

# --- Helpers ---
def menu_text():
    return ("Explore our products:\n"
            "- Loans (Home, Personal, Car)\n"
            "- Credit Cards (Cashback, Travel, Premium)\n"
            "- Accounts (Savings, Salary, Current)\n"
            "Reply with a category or type 'agent'.")

def confirm_text(lead):
    return ("Please confirm your details:\n"
            f"- Name: {lead.get('name')}\n"
            f"- City: {lead.get('city')}\n"
            f"- Email: {lead.get('email')}\n"
            f"- Product: {lead.get('product')}\n"
            "Reply 'Yes' to submit or 'No' to edit.")

def is_valid_email(s):
    return "@" in s and "." in s and " " not in s

def send_text(to, body):
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json"
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": body}
    }
    r = requests.post(GRAPH_URL, headers=headers, data=json.dumps(payload))
    if r.status_code >= 400:
        logging.error(f"send_text error {r.status_code}: {r.text}")

# Example template sender (for approved templates)
def send_template(to, template_name, language="en_US", components=None):
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json"
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": language},
            "components": components or []
        }
    }
    r = requests.post(GRAPH_URL, headers=headers, data=json.dumps(payload))
    if r.status_code >= 400:
        logging.error(f"send_template error {r.status_code}: {r.text}")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "3000")))
