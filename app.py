import os
import json
import requests
import google.generativeai as genai
from flask import Flask, request, jsonify
from dotenv import load_dotenv

# --- 1. Initial Setup and Configuration ---

# Load environment variables from a .env file for security
load_dotenv()

app = Flask(__name__)

# Load credentials from environment variables
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID")
VERIFY_TOKEN = os.getenv("VERIFY_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

# Configure the Google Gemini API with your key
genai.configure(api_key=GEMINI_API_KEY)


# --- 2. Local Product Catalog ---
PRODUCT_CATALOG = {
    "WALLET001": {"name": "Classic Leather Wallet", "description": "Handcrafted leather wallet with six card slots.", "price": "50.00 USD"},
    "BACKPACK002": {"name": "Urban Canvas Backpack", "description": "Durable backpack for daily use with a laptop compartment.", "price": "120.00 USD"},
    "SCARF003": {"name": "Silk Scarf", "description": "A luxurious printed silk scarf, perfect for any season.", "price": "75.00 USD"},
    "WATCH004": {"name": "Chronograph Watch", "description": "Elegant stainless steel watch with a black dial.", "price": "250.00 USD"},
    "SUNGLASSES005": {"name": "Aviator Sunglasses", "description": "Classic aviator style sunglasses with UV protection.", "price": "95.00 USD"},
}


# --- 3. Gemini LLM Integration ---

def get_product_recommendations(user_query):
    """
    Uses Gemini to understand the user's query and recommend product IDs from our local catalog.
    """
    catalog_string = "\n".join([f"- ID: {pid}, Name: {p['name']}, Description: {p['description']}" for pid, p in PRODUCT_CATALOG.items()])

    prompt = f"""
    You are a friendly AI shopping assistant for a WhatsApp store. Your goal is to understand the user's request and recommend relevant products from our catalog.

    Here is our product catalog:
    {catalog_string}

    User's message: "{user_query}"

    Based on the user's message, identify which product IDs are the most relevant.
    If the user is making small talk or asking a general question, respond with a friendly greeting and ask how you can help them shop.
    If you find relevant products, provide a short, conversational response to the user, followed by a JSON object containing a list of the recommended product IDs.

    The JSON object must be on a new line and look exactly like this:
    {{"ids": ["ID1", "ID2"]}}

    If no products match, provide a friendly response and ask the user to describe what they are looking for, followed by this exact JSON object:
    {{"ids": []}}

    Now, provide the response for the given user's message.
    """
    try:
        # FIX: Updated model to a current, valid model name.
        model = genai.GenerativeModel('gemini-2.5-flash')
        response = model.generate_content(prompt)
        
        text_part = response.text
        json_str_start = text_part.find('{')
        
        if json_str_start == -1:
            return text_part, []

        json_str = text_part[json_str_start:]
        conversation_text = text_part[:json_str_start].strip()
        
        recommendations = json.loads(json_str)
        ids = recommendations.get("ids", [])
        
        return conversation_text, ids

    except Exception as e:
        print(f"Error calling Gemini API: {e}")
        return "I'm having a little trouble connecting to my brain right now, please try again in a moment.", []


# --- 4. WhatsApp API Communication ---

def send_whatsapp_message(recipient_id, message):
    url = f"https://graph.facebook.com/v19.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"}
    payload = {"messaging_product": "whatsapp", "to": recipient_id, "type": "text", "text": {"body": message}}
    try:
        requests.post(url, json=payload, headers=headers).raise_for_status()
    except requests.exceptions.RequestException as e:
        print(f"Error sending WhatsApp text message: {e}")


def send_product_list_message(recipient_id, message_body, product_ids):
    if not product_ids:
        send_whatsapp_message(recipient_id, message_body)
        return

    url = f"https://graph.facebook.com/v19.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"}

    rows = []
    for pid in product_ids[:10]:
        if pid in PRODUCT_CATALOG:
            product = PRODUCT_CATALOG[pid]
            rows.append({
                "id": f"buy_{pid}",
                "title": product["name"],
                "description": f"{product['price']} - {product['description']}"
            })

    if not rows:
        send_whatsapp_message(recipient_id, "Sorry, I couldn't find details for those products.")
        return

    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": recipient_id,
        "type": "interactive",
        "interactive": {
            "type": "list",
            "header": {"type": "text", "text": "Here are your options!"},
            "body": {"text": message_body},
            "footer": {"text": "Tap an item to purchase"},
            "action": {
                "button": "View Products",
                "sections": [{"title": "Recommended For You", "rows": rows}]
            }
        }
    }
    try:
        requests.post(url, json=payload, headers=headers).raise_for_status()
    except requests.exceptions.RequestException as e:
        print(f"Error sending WhatsApp list message: {e}")


# --- 5. Flask Webhook Logic ---

@app.route('/webhook', methods=['GET', 'POST'])
def webhook():
    if request.method == 'GET':
        if request.args.get('hub.mode') == 'subscribe' and request.args.get('hub.verify_token') == VERIFY_TOKEN:
            return request.args.get('hub.challenge'), 200
        else:
            return 'Verification token mismatch', 403

    if request.method == 'POST':
        data = request.get_json()
        print(f"Incoming webhook: {json.dumps(data, indent=2)}")
        
        try:
            value = data['entry'][0]['changes'][0]['value']
            
            # FIX: Check if the webhook is for a new message before processing.
            # This ignores status updates (like 'sent', 'delivered', 'read').
            if 'messages' in value:
                message_data = value['messages'][0]
                sender_id = message_data['from']
                message_type = message_data['type']

                if message_type == 'text':
                    user_message = message_data['text']['body']
                    print(f"Received text message from {sender_id}: {user_message}")
                    conversation_text, ids = get_product_recommendations(user_message)
                    send_product_list_message(sender_id, conversation_text, ids)

                elif message_type == 'interactive' and 'list_reply' in message_data['interactive']:
                    list_reply = message_data['interactive']['list_reply']
                    selected_id = list_reply['id']
                    product_id = selected_id.split('_')[1]
                    if product_id in PRODUCT_CATALOG:
                        product_name = PRODUCT_CATALOG[product_id]['name']
                        confirmation_message = f"Thank you for purchasing the {product_name}!\n\nYour order is confirmed. (This is a POC, so no payment was processed.)"
                        send_whatsapp_message(sender_id, confirmation_message)

        except (KeyError, IndexError, TypeError) as e:
            print(f"Error parsing webhook payload: {e}")
            pass

        return 'OK', 200
    
    return 'Method Not Allowed', 405

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=500, debug=True)