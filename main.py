"""
Multi-Quiz Response Automation System
Handles both EpiMinded and EpiNutrition quizzes with different classification systems
"""

import os
import json
import logging
import smtplib
import requests
from datetime import datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Dict, Any, Optional, Tuple
from flask import Flask, request, jsonify
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# Configuration
@dataclass
class Config:
    # LLM Studio Configuration
    # Support legacy LLM_STUDIO_URL and new LLM_BASE_URL env names
    LLM_STUDIO_URL: str = os.getenv("LLM_BASE_URL", os.getenv("LLM_STUDIO_URL", "http://192.168.7.15:1403/v1/chat/completions"))
    LLM_MODEL: str = os.getenv("LLM_MODEL", "local-model")

    # Email Configuration (Hostinger SMTP)
    SMTP_SERVER: str = os.getenv("SMTP_SERVER", "smtp.hostinger.com")
    SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USERNAME: str = os.getenv("SMTP_USERNAME", "")
    SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "")
    FROM_EMAIL: str = os.getenv("FROM_EMAIL", "")

    # Webhook Configuration
    WEBHOOK_SECRET: str = os.getenv("WEBHOOK_SECRET", "your-secret-key")

    # Templates directory
    TEMPLATES_DIR: str = "templates"

    # PDF URLs for each profile (host these PDFs somewhere accessible)
    PDF_URLS: Dict[str, Dict[str, str]] = field(default_factory=lambda: {
        "epiminded": {
            "1": "https://docsend.com/v/hh36z/epiminded-explorer-profile",
            "2": "https://docsend.com/v/hh36z/epiminded_seeker_profile",
            "3": "https://docsend.com/v/hh36z/epiminded_analyzer_profile",
            "4": "https://docsend.com/v/hh36z/epiminded_executor_profile",
        },
        "epinutrition": {
            # Map 1-4 in the classification to the provided env var names
            "1": "https://docsend.com/v/hh36z/epinutrition_unaware_drifter",
            "2": "https://docsend.com/v/hh36z/epinutrition_motivated_seeker",
            "3": "https://docsend.com/v/hh36z/epinutrition_data_driven_analyzer",
            "4": "https://docsend.com/v/hh36z/epinutrition_resilient_reformer",
        }
    })

# Setup logging
logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "DEBUG").upper(), logging.DEBUG),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Logging helpers
def _truncate(text: str, limit: int = 4000) -> str:
    try:
        return text if len(text) <= limit else text[:limit] + "... [truncated]"
    except Exception:
        return "[unserializable]"

def _safe_json(data: Any, limit: int = 4000) -> str:
    try:
        return _truncate(json.dumps(data, ensure_ascii=False, default=str), limit)
    except Exception:
        return "[unserializable json]"

def _redact(text: str) -> str:
    try:
        import re
        # Redact emails and simple passwords
        text = re.sub(r'[\w\.-]+@[\w\.-]+', '[REDACTED_EMAIL]', text)
        text = re.sub(r"(password|pwd|pass)\s*[:=]\s*[^\s\"']+", r"\1=[REDACTED]", text, flags=re.IGNORECASE)
        return text
    except Exception:
        return text

class LLMProcessor:
    """Handles communication with local LLM Studio for both quiz types"""

    def __init__(self, config: Config):
        self.config = config
        self.system_prompts = self._load_system_prompts()

    def _load_system_prompts(self) -> Dict[str, str]:
        """Load system prompts for both quiz types"""
        return {
            "epiminded": """
            Tu es un expert en analyse de personnalité entrepreneuriale pour EpiMinded.

            Analyse les réponses du quiz Strategic Agility et détermine le profil parmi ces 4 types:

            1. EXPLORER - "Je teste rapidement et cherche à rester en avance"
            - Indicateurs: Sélectionne des changements prospectifs multiples comme "AI transforme les outils", "Ce qui marchait hier ne marche plus"
            - Choix: "Je vais analyser rapidement et tester la première contre-stratégie"
            - "Je teste régulièrement, même si imparfait"
            - Pivot stratégique récent (mois/trimestre)
            - Sources d'idées: "Réseaux diversifiés", "Sources ciblées", "Monitoring concurrents"
            - Veut: "Accès aux signaux invisibles", "Conversations avec entrepreneurs agiles"
            - Blind spot: Manque de filtrage, trop d'expérimentation

            2. SEEKER - "Je sais que le changement arrive, mais je ne sais pas par où commencer"
            - Indicateurs: "Les attentes clients évoluent", "Les concurrents bougent plus vite"
            - "Je sais que je devrais agir plus tôt, mais manque de méthode claire"
            - "J'attends des signaux plus clairs avant d'agir"
            - Ajustement stratégique = "L'année dernière" ou "Je ne me souviens pas"
            - Sources: "Feedback client principalement", "Pas encore de méthode claire"
            - Veut: "Méthode claire pour anticiper", "Idées concrètes prêtes à tester"
            - Blind spot: Peur d'être en retard, paralysie d'analyse

            3. ANALYZER - "Je surveille déjà, mesure et m'adapte — mais je veux des inputs plus intelligents"
            - Indicateurs: "AI transforme les outils", "Concurrents plus rapides"
            - "J'observe et collecte des données avant d'agir"
            - "Je surveille mais reste sur mon plan sauf gros changement"
            - Ajustement récent basé sur "Données de performance", "Feedback marché", "Concurrence"
            - Sources: "Métriques internes", "Monitoring concurrent", "Rapports ciblés"
            - Veut: "Signaux invisibles", "Synthèse efficace", "Stratégies mesurables"
            - Blind spot: Rate les patterns long-terme, trop focus KPIs actuels

            4. EXECUTOR - "Je me concentre sur les résultats et l'efficacité"
            - Indicateurs: "Attentes clients évoluent", "Ce qui marchait ne marche plus"
            - "Je reste sur mon plan sauf grosse disruption"
            - "J'attends des signaux clairs" ou "Je respecte mes stratégies originales"
            - Dernier pivot = "L'année dernière" ou "Je ne me souviens pas"
            - Sources: "Feedback client", "Expérience et intuition"
            - Veut: "Idées concrètes prêtes à tester", "Seulement si résultats tangibles"
            - Blind spot: Résistance au changement, processus rigides

            Réponds UNIQUEMENT avec le numéro (1, 2, 3, ou 4) correspondant au profil dominant.
            """,

            "epinutrition": """
            Tu es un expert en analyse de profil métabolique pour EpiNutrition.

            Analyse les réponses du quiz métabolique et détermine le profil parmi ces 4 types:

            1. UNAWARE DRIFTER - "Je pensais aller bien... jusqu'à ce que ce ne soit plus le cas"
            - Indicateurs: Faible conscience nutrition-métabolisme (Q1: 1-4, Q2: Pas confiant)
            - Surpris par les statistiques globales (Q4-Q8: majoritairement faux ou inconscient)
            - Peu de symptômes rapportés ou de diagnostics connus
            - Blind spot: Sous-estime l'impact des choix alimentaires quotidiens

            2. MOTIVATED SEEKER - "Je sais que quelque chose cloche, je ne sais juste pas quoi faire"
            - Indicateurs: Conscience modérée (Q1: 5-7, Q2: Quelque peu confiant)
            - A entendu parler du syndrome métabolique, mais les faits le surprennent
            - Rapporte plusieurs symptômes (Q11) ou diagnostics connus (Q12)
            - Blind spot: A rassemblé des informations mais se sent encore incertain sur ce qui s'applique

            3. DATA-DRIVEN ANALYZER - "Si je peux le mesurer, je peux l'améliorer"
            - Indicateurs: Haute conscience lien nutrition-métabolisme (Q1: 8-10, Q2: Très confiant)
            - Déjà au courant de la graisse viscérale, statistiques globales
            - Suit probablement déjà des métriques de santé
            - Blind spot: Peut trop se concentrer sur les données au détriment de l'intuition corporelle

            4. RESILIENT REFORMER - "J'ai vécu ça, maintenant j'aide les autres à l'éviter"
            - Indicateurs: Souvent a eu un vrai diagnostic (Q12: multiples cochés)
            - Score élevé en conscience (Q13: 8-10)
            - Expérience personnelle avec les problèmes métaboliques
            - Blind spot: Peut projeter son expérience sur tous les autres cas

            Réponds UNIQUEMENT avec le numéro (1, 2, 3, ou 4) correspondant au profil dominant.
            """
        }

    def _parse_classification(self, result: Any, raw_text: str) -> Optional[int]:
        """Try multiple response shapes to extract a class number 1-4."""
        try:
            # OpenAI-style: choices[0].message.content
            if isinstance(result, dict) and "choices" in result and result["choices"]:
                choice0 = result["choices"][0]
                if isinstance(choice0, dict):
                    if "message" in choice0 and isinstance(choice0["message"], dict) and "content" in choice0["message"]:
                        content = str(choice0["message"]["content"]).strip()
                        logger.debug(f"Parsed OpenAI message content='{content}'")
                        import re
                        m = re.search(r"\b([1-4])\b", content)
                        if m:
                            return int(m.group(1))
                    if "text" in choice0:
                        content = str(choice0["text"]).strip()
                        logger.debug(f"Parsed text choice content='{content}'")
                        import re
                        m = re.search(r"\b([1-4])\b", content)
                        if m:
                            return int(m.group(1))

            # Other common shapes
            for key in ("content", "message", "output", "output_text", "result"):
                if isinstance(result, dict) and key in result:
                    content = str(result[key])
                    import re
                    m = re.search(r"\b([1-4])\b", content)
                    if m:
                        return int(m.group(1))

            # Fallback: extract from raw response text
            import re
            m = re.search(r"\b([1-4])\b", raw_text or "")
            if m:
                return int(m.group(1))
        except Exception as e:
            logger.error(f"Classification parse error: {e}")
        return None

    def classify_responses(self, responses: Dict[str, Any], quiz_type: str) -> Optional[int]:
        """Classify user responses using appropriate LLM prompt based on quiz type"""
        try:
            if quiz_type not in self.system_prompts:
                logger.error(f"Unknown quiz type: {quiz_type}")
                return None

            # Format responses for LLM analysis
            #formatted_responses = self._format_responses(responses)
            raw_responses = json.dumps(responses, ensure_ascii=False, default=str)

            payload = {
                "model": self.config.LLM_MODEL,
                "messages": [
                    {"role": "system", "content": self.system_prompts[quiz_type]},
                    #{"role": "user", "content": f"Analyse ces réponses de quiz {quiz_type}:\n{formatted_responses}"}
                    {"role": "user", "content": f"Analyse ces réponses de quiz {quiz_type}:\n{raw_responses}"}
                ],
                "max_tokens": 10,
                "temperature": 0.1
            }

            logger.debug(f"LLM request payload: {_safe_json(payload)}")

            response = requests.post(
                self.config.LLM_STUDIO_URL,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=30
            )

            logger.debug(f"LLM raw response status={response.status_code} body={_truncate(response.text)}")

            if response.status_code == 200:
                raw_text = response.text
                try:
                    result = response.json()
                except Exception:
                    result = None
                parsed = self._parse_classification(result, raw_text)
                if parsed is not None:
                    logger.info(f"Classification parsed={parsed}")
                    return parsed

            logger.error(f"LLM classification failed: {response.status_code} - {response.text}")
            return None

        except Exception as e:
            logger.error(f"Error in LLM classification: {e}")
            return None

    def _format_responses(self, responses: Dict[str, Any]) -> str:
        """Format Typeform responses for LLM analysis"""
        formatted = []

        for answer in responses.get("answers", []):
            question = answer.get("field", {}).get("title", "Question inconnue")

            # Handle different answer types
            if "choice" in answer:
                response_text = answer["choice"]["label"]
            elif "choices" in answer:
                response_text = ", ".join([choice["label"] for choice in answer["choices"]["labels"]])
            elif "text" in answer:
                response_text = answer["text"]
            elif "email" in answer:
                response_text = answer["email"]
            elif "number" in answer:
                response_text = str(answer["number"])
            else:
                response_text = "Réponse non formatée"

            formatted.append(f"Q: {question}\nR: {response_text}\n")

        return "\n".join(formatted)

class EmailSender:
    """Handles email sending via Hostinger SMTP for both quiz types"""

    def __init__(self, config: Config):
        self.config = config

    def send_email(self, to_email: str, quiz_type: str, personality_type: int, user_data: Dict[str, Any]) -> bool:
        """Send personalized email based on quiz type and personality type"""
        try:
            logger.info(f"Preparing email: to={to_email} quiz_type={quiz_type} personality_type={personality_type}")
            # Load email template for quiz type
            template = self._load_template(quiz_type)
            if not template:
                logger.error(f"Template not found for quiz type {quiz_type}")
                return False

            # Get PDF URL for this profile
            pdf_url = self.config.PDF_URLS.get(quiz_type, {}).get(str(personality_type))
            if not pdf_url:
                logger.error(f"PDF URL not found for {quiz_type} profile {personality_type}")
                return False
            logger.info(f"Selected PDF URL={pdf_url}")

            # Personalize template
            personalized_content = self._personalize_template(template, user_data, pdf_url, quiz_type, personality_type)
            logger.debug(f"Email subject preview={personalized_content['subject']}")
            logger.debug(f"Email HTML preview={_truncate(_redact(personalized_content['html']), 4000)}")

            # Create email
            msg = MIMEMultipart('alternative')
            msg['From'] = self.config.FROM_EMAIL
            msg['To'] = to_email
            msg['Subject'] = personalized_content['subject']

            # Add HTML content
            html_part = MIMEText(personalized_content['html'], 'html')
            msg.attach(html_part)

            # Send email
            logger.info(f"Connecting SMTP server={self.config.SMTP_SERVER}:{self.config.SMTP_PORT}")
            with smtplib.SMTP(self.config.SMTP_SERVER, self.config.SMTP_PORT) as server:
                server.ehlo()
                logger.debug("SMTP EHLO completed")
                server.starttls()
                logger.debug("SMTP STARTTLS completed")
                server.login(self.config.SMTP_USERNAME, self.config.SMTP_PASSWORD)
                logger.info("SMTP login succeeded")
                logger.info(f"Sending email From={self.config.FROM_EMAIL} To={to_email}")
                server.send_message(msg)

            logger.info(f"Email sent successfully to {to_email} for {quiz_type} profile {personality_type}")
            return True

        except Exception as e:
            logger.error(f"Error sending email: {e}")
            return False

    def _load_template(self, quiz_type: str) -> Optional[Dict[str, str]]:
        """Load email template based on quiz type"""
        template_files = {
            "epiminded": "epimindedtemplate.html",
            "epinutrition": "epinutritiontemplate.html"
        }

        template_file = template_files.get(quiz_type)
        if not template_file:
            return None

        template_path = Path(self.config.TEMPLATES_DIR) / template_file

        try:
            with open(template_path, 'r', encoding='utf-8') as f:
                html_content = f.read()

            # Subjects for each quiz type
            subjects = {
                "epiminded": "Your EpiMinded Results Are Ready",
                "epinutrition": "Your EpiNutrition Results Are Ready"
            }

            return {
                'html': html_content,
                'subject': subjects.get(quiz_type, "Your Results Are Ready")
            }

        except FileNotFoundError:
            logger.error(f"Template file not found: {template_path}")
            return None

    def _personalize_template(self, template: Dict[str, str], user_data: Dict[str, Any], pdf_url: str, quiz_type: str, personality_type: int) -> Dict[str, str]:
        """Personalize email template with user data and PDF link"""
        # Extract user information
        user_info = self._extract_user_info(user_data)

        # Add PDF URL and additional context
        user_info['RESULT_LINK'] = pdf_url
        user_info['Quiz Type'] = quiz_type.title()
        user_info['Profile Type'] = str(personality_type)

        # Replace placeholders in HTML
        html = template['html']
        for key, value in user_info.items():
            placeholder = f"[{key}]"
            html = html.replace(placeholder, str(value))

        return {
            'html': html,
            'subject': template['subject']
        }

    def _extract_user_info(self, user_data: Dict[str, Any]) -> Dict[str, str]:
        """Extract user information from Typeform responses"""
        info = {
            'First Name': 'There',
            'Email': '',
            'Company': '',
        }

        for answer in user_data.get("answers", []):
            question_title = answer.get("field", {}).get("title", "").lower()

            if "email" in answer:
                info['Email'] = answer["email"]
            elif "prénom" in question_title or "first name" in question_title or "name" in question_title:
                if "text" in answer:
                    info['First Name'] = answer["text"]
            elif "entreprise" in question_title or "company" in question_title:
                if "text" in answer:
                    info['Company'] = answer["text"]

        return info

class QuizAutomationSystem:
    """Main system orchestrating the workflow for both quiz types"""

    def __init__(self):
        self.config = Config()
        self.llm_processor = LLMProcessor(self.config)
        self.email_sender = EmailSender(self.config)

        # Ensure templates directory exists
        Path(self.config.TEMPLATES_DIR).mkdir(exist_ok=True)

    def process_typeform_response(self, webhook_data: Dict[str, Any]) -> Dict[str, Any]:
        """Process incoming Typeform webhook data"""
        try:
            logger.info("Received Typeform webhook")
            logger.debug(f"Webhook payload={_safe_json(webhook_data)}")
            form_response = webhook_data.get("form_response", {})

            # Determine quiz type from forced flag or by detection
            quiz_type = webhook_data.get("quiz_type") or self._determine_quiz_type(webhook_data)
            if not quiz_type:
                return {"status": "error", "message": "Could not determine quiz type"}
            logger.info(f"Determined quiz_type={quiz_type}")

            # Get user email
            user_email = self._extract_email(form_response)
            if not user_email:
                return {"status": "error", "message": "No email found in response"}
            logger.info(f"Extracted user_email={user_email}")

            # Classify personality using appropriate LLM prompt
            personality_type = self.llm_processor.classify_responses(form_response, quiz_type)
            if not personality_type:
                return {"status": "error", "message": "LLM classification failed"}
            logger.info(f"Classification result={personality_type}")

            # Send personalized email with appropriate PDF link
            email_sent = self.email_sender.send_email(user_email, quiz_type, personality_type, form_response)

            if email_sent:
                return {
                    "status": "success",
                    "message": f"Email sent to {user_email} for {quiz_type} profile {personality_type}"
                }
            else:
                return {"status": "error", "message": "Failed to send email"}

        except Exception as e:
            logger.error(f"Error processing Typeform response: {e}")
            return {"status": "error", "message": str(e)}

    def _determine_quiz_type(self, webhook_data: Dict[str, Any]) -> Optional[str]:
        """Determine quiz type from webhook data"""
        try:
            # Method 1: Check form ID (you'll need to configure these)
            form_id = webhook_data.get("form_response", {}).get("form_id")

            # Configure your actual Typeform IDs here (defaults provided)
            epiminded_form_ids = [fid for fid in os.getenv("EPIMINDED_FORM_IDS", "KdYBmq7K").split(",") if fid]
            epinutrition_form_ids = [fid for fid in os.getenv("EPINUTRITION_FORM_IDS", "EquFr0aR").split(",") if fid]

            if form_id in epiminded_form_ids:
                return "epiminded"
            elif form_id in epinutrition_form_ids:
                return "epinutrition"

            # Method 2: Check form title or questions content
            form_definition = webhook_data.get("form_response", {}).get("definition", {})
            title = form_definition.get("title", "").lower()

            if "epiminded" in title or "strategic agility" in title:
                return "epiminded"
            elif "epinutrition" in title or "metabolic" in title or "nutrition" in title:
                return "epinutrition"

            # Method 3: Check URL parameters if available
            # This would require additional webhook configuration

            logger.warning(f"Could not determine quiz type for form_id: {form_id}, title: {title}")
            return None

        except Exception as e:
            logger.error(f"Error determining quiz type: {e}")
            return None

    def _extract_email(self, form_response: Dict[str, Any]) -> Optional[str]:
        """Extract email from Typeform response"""
        for answer in form_response.get("answers", []):
            if "email" in answer:
                return answer["email"]
        return None

# Flask app for webhook endpoint
app = Flask(__name__)
automation_system = QuizAutomationSystem()

@app.route('/webhook/typeform', methods=['POST'])
def typeform_webhook():
    """Handle incoming Typeform webhooks for both quiz types"""
    try:
        logger.info("/webhook/typeform called")
        webhook_data = request.get_json()
        if not webhook_data:
            return jsonify({"error": "No data received"}), 400

        # Process the response
        result = automation_system.process_typeform_response(webhook_data)

        if result["status"] == "success":
            return jsonify(result), 200
        else:
            return jsonify(result), 500

    except Exception as e:
        logger.error(f"Webhook error: {e}")
        return jsonify({"error": "Internal server error"}), 500

@app.route('/webhook/typeform/epiminded', methods=['POST'])
def epiminded_webhook():
    """Dedicated endpoint for EpiMinded quiz (alternative approach)"""
    try:
        webhook_data = request.get_json()
        if not webhook_data:
            return jsonify({"error": "No data received"}), 400

        # Force quiz type
        webhook_data['quiz_type'] = 'epiminded'
        result = automation_system.process_typeform_response(webhook_data)

        if result["status"] == "success":
            return jsonify(result), 200
        else:
            return jsonify(result), 500

    except Exception as e:
        logger.error(f"EpiMinded webhook error: {e}")
        return jsonify({"error": "Internal server error"}), 500

@app.route('/webhook/typeform/epinutrition', methods=['POST'])
def epinutrition_webhook():
    """Dedicated endpoint for EpiNutrition quiz (alternative approach)"""
    try:
        webhook_data = request.get_json()
        if not webhook_data:
            return jsonify({"error": "No data received"}), 400

        # Force quiz type
        webhook_data['quiz_type'] = 'epinutrition'
        result = automation_system.process_typeform_response(webhook_data)

        if result["status"] == "success":
            return jsonify(result), 200
        else:
            return jsonify(result), 500

    except Exception as e:
        logger.error(f"EpiNutrition webhook error: {e}")
        return jsonify({"error": "Internal server error"}), 500

@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({
        "status": "healthy",
        "timestamp": datetime.now().isoformat(),
        "quiz_types": ["epiminded", "epinutrition"]
    }), 200

if __name__ == '__main__':
    # Run Flask app
    app.run(host='0.0.0.0', port=3012, debug=False)
