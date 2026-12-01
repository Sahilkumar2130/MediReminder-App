from app import create_app
from flask import redirect
app = create_app()

if __name__ == "__main__":
    @app.route("/")
    def home():
        return redirect("/login")
    app.run(host="127.0.0.1", port=5000, debug=app.config["DEBUG"])
