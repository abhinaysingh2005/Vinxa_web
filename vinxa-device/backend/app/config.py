import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / '.env')

class Settings:
    def __init__(self):
        self.provider = os.getenv('TRANSCRIPTION_PROVIDER', 'mock').lower()
        self.deepgram_key = os.getenv('DEEPGRAM_API_KEY', '')
        self.model = os.getenv('DEEPGRAM_MODEL', 'nova-3')
        self.language = os.getenv('DEEPGRAM_LANGUAGE', 'en')
        self.groq_key = os.getenv('GROQ_API_KEY', '')
        self.groq_model = os.getenv('GROQ_MODEL', 'openai/gpt-oss-120b')
        self.groq_fast_model = os.getenv('GROQ_FAST_MODEL', 'openai/gpt-oss-20b')
        self.groq_fallback_model = os.getenv('GROQ_FALLBACK_MODEL', '')
        self.groq_tpm = max(0,int(os.getenv('VINXA_GROQ_TPM','7000')))
        self.groq_reserve = max(0,int(os.getenv('VINXA_GROQ_RESERVE','2500')))
        self.refinement_max_chars = max(0,int(os.getenv('VINXA_REFINEMENT_MAX_CHARS','1500')))
        self.report_batch_chars = max(1000,int(os.getenv('VINXA_REPORT_BATCH_CHARS','4500')))
        self.background_visual = os.getenv('VINXA_BACKGROUND_VISUAL','false').lower()=='true'
        self.insight_interval = max(30,int(os.getenv('VINXA_INSIGHT_INTERVAL','90')))
        self.db_path = str(ROOT / os.getenv('VINXA_DB_PATH', 'data/vinxa.sqlite3'))
        self.db_url = os.getenv('VINXA_DB_URL', '')
        self.semantic_search = os.getenv('VINXA_SEMANTIC_SEARCH', 'false').lower() == 'true'
        self.tts_enabled = os.getenv('VINXA_TTS_ENABLED', 'true').lower() == 'true'
        self.tts_model = os.getenv('VINXA_TTS_MODEL', 'aura-2-asteria-en')
        self.proactive_voice = os.getenv('VINXA_PROACTIVE_VOICE', 'false').lower() == 'true'
        self.live_insights = os.getenv('VINXA_LIVE_INSIGHTS', 'true').lower() == 'true'
        self.production = os.getenv('VINXA_PRODUCTION','false').lower()=='true'
        self.admin_password = os.getenv('VINXA_ADMIN_PASSWORD','')
        self.allowed_hosts = [x.strip() for x in os.getenv('VINXA_ALLOWED_HOSTS','localhost,127.0.0.1,[::1],testserver').split(',') if x.strip()]
        self.device_token = os.getenv('DEVICE_TOKEN', 'local-development-token')
        if self.provider not in ('mock', 'deepgram'):
            raise ValueError('TRANSCRIPTION_PROVIDER must be mock or deepgram')
        if self.provider == 'deepgram' and not self.deepgram_key:
            raise ValueError('Set DEEPGRAM_API_KEY in .env for real transcription')
