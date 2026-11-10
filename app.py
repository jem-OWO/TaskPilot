from flask import Flask, render_template

from db import init_db

app = Flask(__name__)

# 애플리케이션 시작 시 데이터베이스 초기화 (테이블 생성 및 검증)
init_db()


@app.route("/")
def index():
    return render_template("index.html")


if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)

