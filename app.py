# app.py
import os
from flask import Flask, render_template, request, redirect, url_for, session, flash, send_from_directory
import mysql.connector
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from email.message import EmailMessage
import smtplib
import config  # config.py (created from config_example.py)

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.config['UPLOAD_FOLDER'] = config.UPLOAD_FOLDER

# Ensure upload folder exists
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

def get_db_connection():
    return mysql.connector.connect(
        host=config.DB_HOST,
        user=config.DB_USER,
        password=config.DB_PASS,
        database=config.DB_NAME
    )

# SIMPLE EMAIL SENDER (Gmail SMTP SSL)
def send_email(to_email, subject, body):
    try:
        msg = EmailMessage()
        msg['Subject'] = subject
        msg['From'] = config.GMAIL_USER
        msg['To'] = to_email
        msg.set_content(body)

        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as smtp:
            smtp.login(config.GMAIL_USER, config.GMAIL_PASS)
            smtp.send_message(msg)
    except Exception as e:
        print("Email send error:", e)


def current_user():
    if 'user_id' not in session:
        return None
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT id, name, email, is_admin FROM users WHERE id=%s", (session['user_id'],))
    user = cur.fetchone()
    cur.close()
    conn.close()
    return user

# ROUTES
@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/register', methods=['GET','POST'])
def register():
    if request.method == 'POST':
        name = request.form['name'].strip()
        email = request.form['email'].strip().lower()
        password = request.form['password']
        hashed = generate_password_hash(password)

        conn = get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("INSERT INTO users (name, email, password) VALUES (%s,%s,%s)", (name,email,hashed))
            conn.commit()
            flash("Registration successful. Please login.", "success")
            return redirect(url_for('login'))
        except mysql.connector.IntegrityError:
            flash("Email already registered.", "danger")
        finally:
            cur.close()
            conn.close()

    return render_template('register.html')

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        email = request.form['email'].strip().lower()
        password = request.form['password']
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT * FROM users WHERE email=%s", (email,))
        user = cur.fetchone()
        cur.close()
        conn.close()
        if user and check_password_hash(user['password'], password):
            session['user_id'] = user['id']
            session['is_admin'] = bool(user['is_admin'])
            flash("Logged in successfully.", "success")
            return redirect(url_for('dashboard'))
        else:
            flash("Invalid credentials.", "danger")

    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash("Logged out.", "info")
    return redirect(url_for('login'))

@app.route('/dashboard')
def dashboard():
    user = current_user()
    if not user:
        return redirect(url_for('login'))

    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    if user['is_admin']:
        cur.execute("SELECT t.*, u.name as requester FROM tickets t LEFT JOIN users u ON t.user_id=u.id ORDER BY t.created_at DESC")
    else:
        cur.execute("SELECT t.*, u.name as requester FROM tickets t LEFT JOIN users u ON t.user_id=u.id WHERE t.user_id=%s ORDER BY t.created_at DESC", (user['id'],))
    tickets = cur.fetchall()
    cur.close()
    conn.close()
    return render_template('dashboard.html', user=user, tickets=tickets)

@app.route('/raise_ticket', methods=['GET','POST'])
def raise_ticket():
    user = current_user()
    if not user:
        return redirect(url_for('login'))

    if request.method == 'POST':
        title = request.form['title']
        description = request.form.get('description','')
        category = request.form.get('category','General')
        priority = request.form.get('priority','Normal')

        attachment = None
        if 'attachment' in request.files:
            f = request.files['attachment']
            if f and f.filename:
                filename = secure_filename(f.filename)
                save_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                f.save(save_path)
                attachment = filename

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""INSERT INTO tickets (user_id, title, description, category, priority, attachment)
                       VALUES (%s,%s,%s,%s,%s,%s)""",
                    (user['id'], title, description, category, priority, attachment))
        conn.commit()
        ticket_id = cur.lastrowid
        cur.close()
        conn.close()

        # Send email to the user (and optionally admin)
        send_email(user['email'],
                   f"Ticket Created: #{ticket_id} - {title}",
                   f"Your ticket has been created.\nTicket ID: {ticket_id}\nTitle: {title}\nPriority: {priority}\nStatus: Open\n\nWe will respond soon.")

        flash("Ticket raised successfully.", "success")
        return redirect(url_for('dashboard'))

    return render_template('raise_ticket.html', user=user)

@app.route('/ticket/<int:ticket_id>', methods=['GET','POST'])
def ticket_detail(ticket_id):
    user = current_user()
    if not user:
        return redirect(url_for('login'))

    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT t.*, u.name as requester_email FROM tickets t LEFT JOIN users u ON t.user_id=u.id WHERE t.id=%s", (ticket_id,))
    ticket = cur.fetchone()

    if not ticket:
        cur.close()
        conn.close()
        flash("Ticket not found.", "danger")
        return redirect(url_for('dashboard'))

    # Update status / assign (admin only)
    if request.method == 'POST' and user['is_admin']:
        action = request.form.get('action')
        if action == 'assign':
            assigned_to = request.form.get('assigned_to')  # user id
            cur.execute("UPDATE tickets SET assigned_to=%s WHERE id=%s", (assigned_to, ticket_id))
            conn.commit()
            # notify assigned person if email exists
            cur.execute("SELECT email FROM users WHERE id=%s", (assigned_to,))
            assigned_user = cur.fetchone()
            if assigned_user and assigned_user.get('email'):
                send_email(assigned_user['email'], f"Ticket Assigned: #{ticket_id}", f"You have been assigned ticket #{ticket_id}.")
            flash("Ticket assigned.", "success")
        elif action == 'status':
            new_status = request.form.get('status')
            cur.execute("UPDATE tickets SET status=%s WHERE id=%s", (new_status, ticket_id))
            conn.commit()
            # notify requester
            cur.execute("SELECT u.email FROM users u JOIN tickets t ON u.id=t.user_id WHERE t.id=%s", (ticket_id,))
            req_email = cur.fetchone()
            if req_email and req_email.get('email'):
                send_email(req_email['email'], f"Ticket Updated: #{ticket_id}", f"Status changed to {new_status} for ticket #{ticket_id}.")
            flash("Status updated.", "success")

        # refresh ticket
        cur.execute("SELECT t.*, u.name as requester_email FROM tickets t LEFT JOIN users u ON t.user_id=u.id WHERE t.id=%s", (ticket_id,))
        ticket = cur.fetchone()

    # Load possible assignees (admins / staff)
    cur.execute("SELECT id, name, email FROM users WHERE is_admin=1")
    admins = cur.fetchall()

    cur.close()
    conn.close()
    return render_template('ticket.html', user=user, ticket=ticket, admins=admins)

@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

@app.route('/home')
def home():
    return render_template('home.html')

@app.route('/about')
def about():
    return render_template('about.html')

if __name__ == '__main__':
    app.run(debug=True)
