import os
from dotenv import load_dotenv
from app import create_app

# Load environment variables from .env file
load_dotenv()

app = create_app()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    host = os.environ.get('FLASK_BIND_HOST', '127.0.0.1')
    debug_mode = os.environ.get('FLASK_DEBUG', 'true').lower() == 'true'
    use_debugger = os.environ.get('FLASK_ENABLE_INTERACTIVE_DEBUGGER', 'false').lower() == 'true'
    app.run(host=host, port=port, debug=debug_mode, use_debugger=use_debugger)
