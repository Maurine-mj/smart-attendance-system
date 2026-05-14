from flask import Flask, request, jsonify, render_template, redirect, url_for, flash
import psycopg2
from datetime import datetime
from flask import flash 
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from flask import send_file
import io


app = Flask(__name__)
app.secret_key = 'any_random_string_here_for_now'

def get_db_connection():
    return psycopg2.connect(
        dbname="attendance_system",
        user="postgres",
        password="Momo@m.j8268",
        host="localhost",
        port="5432"
    )

# DATABASE CONNECTION
conn = psycopg2.connect(
    dbname="attendance_system",
    user="postgres",
    password="Momo@m.j8268",
    host="localhost",
    port="5432"
)

cursor = conn.cursor()

# HOME ROUTE
@app.route('/')
def home():
    return render_template('home.html')
    

@app.route('/finance-dashboard')
def finance_dashboard():
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("""
    SELECT
        s.student_id,
        s.name,
        s.reg_no,
        f.fee,
        f.paid,
        (f.fee - f.paid) AS balance,
        CASE
            WHEN (f.fee - f.paid) <= 0 THEN 'Cleared'
            ELSE 'Pending'
        END AS status
    FROM students s
    JOIN student_finance f
    ON s.student_id = f.student_id
""")

    finance_data = cur.fetchall()

    cur.close()
    conn.close()

    return render_template(
        'finance_dashboard.html',
        finance_data=finance_data
    )


@app.route('/deposit', methods=['POST'])
def deposit():
    student_id = request.form['student_id']
    amount = request.form.get('amount')

    if not amount or amount.strip() == "":
        return "Please enter a valid amount", 400

    try:
        amount = int(amount)
    except ValueError:
        return "Amount must be a number", 400

    conn = get_db_connection()
    cur = conn.cursor()

    # only update PAID
    cur.execute("""
        UPDATE student_finance
        SET paid = paid + %s
        WHERE student_id = %s
    """, (amount, student_id))

    conn.commit()
    cur.close()
    conn.close()

    return "Payment updated successfully"  


@app.route('/admin-dashboard')
def admin_dashboard():
    conn = get_db_connection()
    cur = conn.cursor()

    # students
    cur.execute("""
        SELECT student_id, name, reg_no
        FROM students
        ORDER BY name
    """)
    students = cur.fetchall()

    # units
    cur.execute("""
        SELECT unit_id, unit_name, unit_code, year, course
        FROM units
        ORDER BY unit_name
    """)
    units = cur.fetchall()

    cur.close()
    conn.close()

    return render_template(
        'admin_dashboard.html',
        students=students,
        units=units
    )


def get_unit_total_classes(cur, unit_id):
    cur.execute("""
        SELECT total_classes
        FROM units
        WHERE unit_id = %s
    """, (unit_id,))

    result = cur.fetchone()
    return result[0] if result and result[0] else 14


@app.route('/admin/view_class_report')
def admin_view_class_report():
    unit_code = request.args.get('unit_code')

    conn = get_db_connection()
    cur = conn.cursor()

    # 1. Get unit + lecturer
    cur.execute("""
        SELECT u.unit_id, u.unit_name, l.name, l.staff_id
        FROM units u
        JOIN lecturers l ON u.lecturer_id = l.lecturer_id
        WHERE u.unit_code = %s
    """, (unit_code,))
    
    unit = cur.fetchone()

    if not unit:
        return "Unit not found", 404

    unit_id, unit_name, lecturer_name, staff_id = unit

    # 2. FIXED: Expected total classes (STANDARDIZED)
    TOTAL_CLASSES = 14

    # 3. Conducted classes (REAL sessions held)
    cur.execute("""
        SELECT COUNT(DISTINCT week_number)
        FROM active_class
        WHERE unit_id = %s
    """, (unit_id,))
    
    conducted_classes = cur.fetchone()[0] or 0

    # 4. Student attendance (FIXED LOGIC - uses TOTAL_CLASSES, not DB count)
    cur.execute("""
        SELECT 
            s.name,
            s.reg_no,
            COALESCE(
                COUNT(CASE WHEN ca.status = 'PRESENT' THEN 1 END)
                * 100.0 / %s,
            0) AS attendance_percentage
        FROM students s
        JOIN student_units su ON s.student_id = su.student_id
        LEFT JOIN class_attendance ca 
            ON ca.student_id = s.student_id
        LEFT JOIN active_class ac
            ON ca.session_id = ac.id
            AND ac.unit_id = %s
        WHERE su.unit_id = %s
        GROUP BY s.name, s.reg_no
        ORDER BY s.name
    """, (TOTAL_CLASSES, unit_id, unit_id))

    students = cur.fetchall()

    # 5. Overall attendance (average of student percentages)
    cur.execute("""
        SELECT COALESCE(AVG(student_attendance), 0)
        FROM (
            SELECT 
                s.student_id,
                COUNT(CASE WHEN ca.status = 'PRESENT' THEN 1 END)
                * 100.0 / %s AS student_attendance
            FROM students s
            JOIN student_units su ON s.student_id = su.student_id
            LEFT JOIN class_attendance ca 
                ON ca.student_id = s.student_id
            LEFT JOIN active_class ac
                ON ca.session_id = ac.id
                AND ac.unit_id = %s
            WHERE su.unit_id = %s
            GROUP BY s.student_id
        ) sub;
    """, (TOTAL_CLASSES, unit_id, unit_id))

    overall_attendance = cur.fetchone()[0] or 0

    cur.close()
    conn.close()

    return render_template(
        "admin_class_report.html",
        unit_name=unit_name,
        unit_code=unit_code,
        lecturer_name=lecturer_name,
        staff_id=staff_id,
        students=students,
        conducted_classes=conducted_classes,
        total_weeks=TOTAL_CLASSES,
        overall_attendance=round(overall_attendance, 2)
    )


@app.route('/admin/download-class-report/<unit_code>')
def download_class_report(unit_code):

    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("""
        SELECT u.unit_id, u.unit_name, l.name, l.staff_id
        FROM units u
        JOIN lecturers l ON u.lecturer_id = l.lecturer_id
        WHERE u.unit_code = %s
    """, (unit_code,))

    unit = cur.fetchone()
    if not unit:
        return "Unit not found", 404

    unit_id, unit_name, lecturer_name, staff_id = unit

    TOTAL_CLASSES = 14

    cur.execute("""
        SELECT s.name, s.reg_no,
        COALESCE(
            COUNT(CASE WHEN ca.status='PRESENT' THEN 1 END)
            *100.0/%s,0)
        FROM students s
        JOIN student_units su ON s.student_id = su.student_id
        LEFT JOIN class_attendance ca ON ca.student_id = s.student_id
        LEFT JOIN active_class ac ON ca.session_id = ac.id AND ac.unit_id = %s
        WHERE su.unit_id = %s
        GROUP BY s.name, s.reg_no
    """, (TOTAL_CLASSES, unit_id, unit_id))

    rows = cur.fetchall()

    cur.close()
    conn.close()

    # PDF in memory
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer)

    styles = getSampleStyleSheet()
    title = Paragraph(f"{unit_name} ({unit_code}) Attendance Report", styles["Title"])

    data = [["Name", "Reg No", "Attendance %"]]

    for r in rows:
        data.append([r[0], r[1], f"{round(r[2] or 0,2)}%"])

    table = Table(data)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.grey),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('GRID', (0,0), (-1,-1), 1, colors.black),
    ]))

    doc.build([title, table])

    buffer.seek(0)

    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"{unit_code}_report.pdf",
        mimetype='application/pdf'
    )


@app.route('/admin/view_cat_report', methods=['GET', 'POST'])
def admin_view_cat_report():
    # 1. Capture data regardless of how it's sent (Form or URL)
    unit_code = request.args.get('unit_code') or request.form.get('unit_code')
    cat_number = request.args.get('cat_number') or request.form.get('cat_number')

    # 2. Validation redirect
    if not unit_code or not cat_number:
        flash("Unit code and CAT number are required.", "warning")
        return redirect(url_for('admin_dashboard'))

    conn = get_db_connection()
    cur = conn.cursor()

    try:
        # 3. Fetch Unit and Lecturer Details
        cur.execute("""
            SELECT u.unit_id, u.unit_name, l.name, l.staff_id
            FROM units u
            JOIN lecturers l ON u.lecturer_id = l.lecturer_id
            WHERE u.unit_code = %s
        """, (unit_code,))
        unit = cur.fetchone()

        if not unit:
            flash(f"Unit {unit_code} not found.", "error")
            return redirect(url_for('admin_dashboard'))

        unit_id, unit_name, lecturer_name, staff_id = unit

        # 4. Fetch Student Attendance for specific CAT
        cur.execute("""
            SELECT 
                s.name, 
                s.reg_no,
                COALESCE(
                    COUNT(CASE WHEN ca.status = 'PRESENT' THEN 1 END), 
                0) as attended
            FROM students s
            JOIN student_units su ON s.student_id = su.student_id
            LEFT JOIN cat_attendance ca ON ca.student_id = s.student_id AND ca.cat_number = %s
            LEFT JOIN active_cat ac ON ca.session_id = ac.id AND ac.unit_id = %s
            WHERE su.unit_id = %s
            GROUP BY s.name, s.reg_no, s.student_id
            ORDER BY s.name
        """, (cat_number, unit_id, unit_id))
        students = cur.fetchall()

        # 5. Calculate Overall Average
        cur.execute("""
            SELECT COALESCE(AVG(attendance), 0)
            FROM (
                SELECT CASE WHEN ca.status = 'PRESENT' THEN 100.0 ELSE 0.0 END as attendance
                FROM student_units su
                LEFT JOIN cat_attendance ca ON ca.student_id = su.student_id AND ca.cat_number = %s
                WHERE su.unit_id = %s
            ) sub
        """, (cat_number, unit_id))
        overall_attendance = cur.fetchone()[0] or 0

        return render_template(
            "admin_cat_report.html",
            unit_name=unit_name,
            unit_code=unit_code,
            lecturer_name=lecturer_name,
            staff_id=staff_id,
            students=students,
            overall_attendance=round(overall_attendance, 2),
            cat_number=cat_number
        )

    except Exception as e:
        print(f"Error: {e}")
        return "Internal Server Error", 500
    finally:
        cur.close()
        conn.close()


@app.route('/admin/download-cat-report/<unit_code>/<cat_number>')
def download_cat_report(unit_code, cat_number):

    conn = get_db_connection()
    cur = conn.cursor()

    # Get Unit + Lecturer
    cur.execute("""
        SELECT
            u.unit_id,
            u.unit_name,
            l.name,
            l.staff_id
        FROM units u
        JOIN lecturers l
            ON u.lecturer_id = l.lecturer_id
        WHERE u.unit_code = %s
    """, (unit_code,))

    unit = cur.fetchone()

    if not unit:
        return "Unit not found", 404

    unit_id, unit_name, lecturer_name, staff_id = unit

    # Attendance data
    cur.execute("""
        SELECT
            s.name,
            s.reg_no,

            COALESCE(
                COUNT(
                    CASE
                        WHEN ca.status = 'PRESENT'
                        THEN 1
                    END
                ) * 100.0 / 1,
            0)

        FROM students s

        JOIN student_units su
            ON s.student_id = su.student_id

        LEFT JOIN cat_attendance ca
            ON ca.student_id = s.student_id
            AND ca.cat_number = %s

        LEFT JOIN active_cat ac
            ON ca.session_id = ac.id
            AND ac.unit_id = %s

        WHERE su.unit_id = %s

        GROUP BY s.name, s.reg_no
        ORDER BY s.name
    """, (cat_number, unit_id, unit_id))

    rows = cur.fetchall()

    cur.close()
    conn.close()

    # Generate PDF
    buffer = io.BytesIO()

    doc = SimpleDocTemplate(buffer)

    styles = getSampleStyleSheet()

    elements = []

    title = Paragraph(
        f"{unit_name} ({unit_code}) - CAT/RAT {cat_number} Report",
        styles['Title']
    )

    lecturer_info = Paragraph(
        f"Lecturer: {lecturer_name} ({staff_id})",
        styles['BodyText']
    )

    elements.append(title)
    elements.append(lecturer_info)

    data = [["Student Name", "Reg No", "Attendance %"]]

    for row in rows:
        data.append([
            row[0],
            row[1],
            f"{round(row[2] or 0, 2)}%"
        ])

    table = Table(data)

    table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.grey),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('GRID', (0,0), (-1,-1), 1, colors.black),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
    ]))

    elements.append(table)

    doc.build(elements)

    buffer.seek(0)

    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"{unit_code}_CAT_{cat_number}_report.pdf",
        mimetype='application/pdf'
    )


@app.route('/admin/view_exam_report', methods=['GET', 'POST'])
def admin_view_exam_report():
    # Capture data from URL or Form
    unit_code = request.args.get('unit_code') or request.form.get('unit_code')
    
    if not unit_code:
        flash("Unit code is required.", "warning")
        return redirect(url_for('admin_dashboard'))

    conn = get_db_connection()
    cur = conn.cursor()

    try:
        # 1. Fetch Unit and Lecturer Details
        cur.execute("""
            SELECT u.unit_id, u.unit_name, l.name, l.staff_id
            FROM units u
            JOIN lecturers l ON u.lecturer_id = l.lecturer_id
            WHERE u.unit_code = %s
        """, (unit_code,))
        unit = cur.fetchone()

        if not unit:
            flash(f"Unit {unit_code} not found.", "error")
            return redirect(url_for('admin_dashboard'))

        unit_id, unit_name, lecturer_name, staff_id = unit

        # 2. Fetch Student Attendance for Exam
        # We assume exam_attendance table exists or use the same logic as CAT
        cur.execute("""
            SELECT 
                s.name, 
                s.reg_no,
                COALESCE(
                    COUNT(CASE WHEN ea.status = 'PRESENT' THEN 1 END), 
                0) as attended
            FROM students s
            JOIN student_units su ON s.student_id = su.student_id
            LEFT JOIN exam_attendance ea ON ea.student_id = s.student_id
            LEFT JOIN active_exam ae ON ea.session_id = ae.id AND ae.unit_id = %s
            WHERE su.unit_id = %s
            GROUP BY s.name, s.reg_no, s.student_id
            ORDER BY s.name
        """, (unit_id, unit_id))
        students = cur.fetchall()

        # 3. Calculate Overall Average
        cur.execute("""
            SELECT COALESCE(AVG(attendance), 0)
            FROM (
                SELECT CASE WHEN ea.status = 'PRESENT' THEN 100.0 ELSE 0.0 END as attendance
                FROM student_units su
                LEFT JOIN exam_attendance ea ON ea.student_id = su.student_id
                WHERE su.unit_id = %s
            ) sub
        """, (unit_id,))
        overall_attendance = cur.fetchone()[0] or 0

        return render_template(
            "admin_exam_report.html",
            unit_name=unit_name,
            unit_code=unit_code,
            lecturer_name=lecturer_name,
            staff_id=staff_id,
            students=students,
            overall_attendance=round(overall_attendance, 2)
        )

    except Exception as e:
        print(f"Error: {e}")
        return "Internal Server Error", 500
    finally:
        cur.close()
        conn.close()

@app.route('/admin/download-exam-report/<unit_code>')
def download_exam_report(unit_code):
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("""
        SELECT u.unit_id, u.unit_name, l.name, l.staff_id
        FROM units u
        JOIN lecturers l ON u.lecturer_id = l.lecturer_id
        WHERE u.unit_code = %s
    """, (unit_code,))

    unit = cur.fetchone()
    if not unit: return "Unit not found", 404

    unit_id, unit_name, lecturer_name, staff_id = unit

    cur.execute("""
        SELECT s.name, s.reg_no,
        CASE WHEN ea.status = 'PRESENT' THEN 'PRESENT' ELSE 'ABSENT' END
        FROM students s
        JOIN student_units su ON s.student_id = su.student_id
        LEFT JOIN exam_attendance ea ON ea.student_id = s.student_id
        LEFT JOIN active_exam ae ON ea.session_id = ae.id AND ae.unit_id = %s
        WHERE su.unit_id = %s
        ORDER BY s.name
    """, (unit_id, unit_id))

    rows = cur.fetchall()
    cur.close()
    conn.close()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer)
    styles = getSampleStyleSheet()
    
    elements = []
    elements.append(Paragraph(f"FINAL EXAMINATION REPORT", styles["Title"]))
    elements.append(Paragraph(f"Unit: {unit_name} ({unit_code})", styles["Heading2"]))
    elements.append(Paragraph(f"Lecturer: {lecturer_name}", styles["Normal"]))
    
    data = [["Student Name", "Reg No", "Status"]]
    for r in rows:
        data.append([r[0], r[1], r[2]])

    table = Table(data)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#1e293b')),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('GRID', (0,0), (-1,-1), 1, colors.black),
        ('PADDING', (0,0), (-1,-1), 6)
    ]))
    elements.append(table)

    doc.build(elements)
    buffer.seek(0)

    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"{unit_code}_Exam_Report.pdf",
        mimetype='application/pdf'
    )


@app.route('/unit-management')
def unit_management():
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("""
        SELECT unit_id, unit_name, unit_code, year, course
        FROM units
        ORDER BY unit_name
    """)
    units = cur.fetchall()

    cur.close()
    conn.close()

    return render_template(
        'unit_management.html',
        units=units,
        show_actions=True
    )


@app.route('/timetable/semester/<semester>')
def timetable_by_semester(semester):
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("""
        SELECT u.unit_name, u.unit_code, t.day, t.time
        FROM timetable t
        JOIN units u ON t.unit_id = u.unit_id
        WHERE u.year = %s
        ORDER BY t.day, t.time
    """, (semester,))

    rows = cur.fetchall()

    timetable_entries = []
    for row in rows:
        timetable_entries.append({
            "unit": row[0],
            "code": row[1],
            "day": row[2],
            "time": row[3],
            "venue": "TBA"   # since not in DB
        })

    cur.close()
    conn.close()

    return render_template(
        "timetable_view.html",
        timetable_entries=timetable_entries,
        semester=semester
    )


@app.route('/units/year/<year>')
def units_by_year(year):
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("""
        SELECT unit_id, unit_name, unit_code, year, course
        FROM units
        WHERE TRIM(year) LIKE %s
        ORDER BY unit_name
    """, (f"{year}%",))

    units = cur.fetchall()

    cur.close()
    conn.close()

    return render_template(
        "unit_management.html",
        units=units,
        selected_filter=f"Year {year}",
        show_actions=False
    )


@app.route('/units/semester/<semester>')
def units_by_semester(semester):
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("""
        SELECT unit_id, unit_name, unit_code, year, course
        FROM units
        WHERE TRIM(year) = %s
        ORDER BY unit_name
    """, (semester,))

    units = cur.fetchall()

    cur.close()
    conn.close()

    return render_template(
        "unit_management.html",
        units=units,
        selected_filter=f"Semester {semester}",
        show_actions=False
    )


@app.route('/add-unit', methods=['POST'])
def add_unit():
    unit_name = request.form['unit_name']
    unit_code = request.form['unit_code']
    year = request.form['year']
    course = request.form['course']
    lecturer_id = request.form['lecturer_id']

    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("""
        INSERT INTO units (unit_name, unit_code, year, course, lecturer_id)
        VALUES (%s, %s, %s, %s, %s)
    """, (unit_name, unit_code, year, course, lecturer_id))

    conn.commit()
    cur.close()
    conn.close()

    return redirect('/unit-management')


@app.route('/delete-unit/<int:unit_id>')
def delete_unit(unit_id):
    conn = get_db_connection()
    cur = conn.cursor()

    # First delete from timetable
    cur.execute("""
        DELETE FROM timetable
        WHERE unit_id = %s
    """, (unit_id,))

    # Then delete from units
    cur.execute("""
        DELETE FROM units
        WHERE unit_id = %s
    """, (unit_id,))

    conn.commit()
    cur.close()
    conn.close()

    return redirect('/unit-management')


@app.route('/update-unit/<int:unit_id>', methods=['POST'])
def update_unit(unit_id):
    unit_name = request.form['unit_name']
    unit_code = request.form['unit_code']

    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("""
        UPDATE units
        SET unit_name = %s,
            unit_code = %s
        WHERE unit_id = %s
    """, (unit_name, unit_code, unit_id))

    conn.commit()
    cur.close()
    conn.close()

    return redirect('/unit-management')


@app.route('/lecturers')
def lecturers():
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("""
        SELECT lecturer_id, name, staff_id
        FROM lecturers
        ORDER BY name
    """)

    lecturers = cur.fetchall()

    cur.close()
    conn.close()

    return render_template(
        'lecturers.html',
        lecturers=lecturers
    )


@app.route('/lecturer-dashboard')
def lecturer_dashboard():
    return render_template('lecturer_dashboard.html')
    

@app.route('/lecturer/start-class', methods=['POST'])
def start_class():
    unit_code = request.form['unit_code']
    staff_id = request.form['staff_id']
    week_number = request.form.get('week_number', 1)

    conn = get_db_connection()
    cur = conn.cursor()

    try:
        # 1. Verify unit & lecturer
        cur.execute("SELECT unit_id, unit_name FROM units WHERE unit_code = %s", (unit_code,))
        unit = cur.fetchone()
        cur.execute("SELECT lecturer_id FROM lecturers WHERE staff_id = %s", (staff_id,))
        lecturer = cur.fetchone()

        if not unit or not lecturer:
            flash("Invalid Unit or Staff ID", "error")
            return redirect(url_for('lecturer_dashboard'))

        unit_id, unit_name, lecturer_id = unit[0], unit[1], lecturer[0]

        # 2. RESUME LOGIC: Check if an ACTIVE session already exists for this week
        cur.execute("""
            SELECT id FROM active_class 
            WHERE unit_id = %s AND week_number = %s AND status = 'ACTIVE'
            LIMIT 1
        """, (unit_id, week_number))
        existing_session = cur.fetchone()

        if existing_session:
            session_id = existing_session[0]
        else:
            # Create new session only if one doesn't exist
            cur.execute("""
                INSERT INTO active_class (unit_id, lecturer_id, week_number, status)
                VALUES (%s, %s, %s, 'ACTIVE')
                RETURNING id
            """, (unit_id, lecturer_id, week_number))
            session_id = cur.fetchone()[0]

        # 3. Fetch registered students
        cur.execute("""
            SELECT s.name, s.reg_no, s.student_id
            FROM student_units su
            JOIN students s ON su.student_id = s.student_id
            WHERE su.unit_id = %s ORDER BY s.name
        """, (unit_id,))
        students = cur.fetchall()

        # 4. DUPLICATE FILTER: Fetch only the LATEST record per student per week
        # This prevents showing ✔ and ✖ at the same time if multiple sessions existed
        cur.execute("""
            SELECT DISTINCT ON (student_id, week_number) 
                student_id, week_number, status
            FROM class_attendance 
            WHERE session_id IN (
                SELECT id FROM active_class WHERE unit_id = %s
            )
            ORDER BY student_id, week_number, time_signed DESC
        """, (unit_id,))
        attendance_records = cur.fetchall()

        conn.commit()
        return render_template(
            "class_session.html",
            students=students,
            unit_name=unit_name,
            unit_code=unit_code,
            session_id=session_id,
            week_number=week_number,
            attendance_records=attendance_records
        )
    except Exception as e:
        conn.rollback()
        flash(f"Error starting session: {str(e)}", "error")
        return redirect(url_for('lecturer_dashboard'))
    finally:
        cur.close()
        conn.close()

@app.route('/lecturer/end-class', methods=['POST'])
def end_class():
    session_id = request.form['session_id']
    conn = get_db_connection()
    cur = conn.cursor()

    try:
        # 1. Get session info
        cur.execute("SELECT status, unit_id, week_number FROM active_class WHERE id = %s", (session_id,))
        res = cur.fetchone()
        if not res: return "Session not found", 404
        
        status, unit_id, week_number = res

        # 2. Only perform the "End Logic" if the session is still ACTIVE
        if status == 'ACTIVE':
            # Mark ABSENT for those not scanned
            cur.execute("""
                INSERT INTO class_attendance (session_id, student_id, status, time_signed, week_number)
                SELECT %s, su.student_id, 'ABSENT', NOW(), %s
                FROM student_units su
                WHERE su.unit_id = %s
                AND NOT EXISTS (
                    SELECT 1 FROM class_attendance ca 
                    WHERE ca.session_id = %s AND ca.student_id = su.student_id
                )
            """, (session_id, week_number, unit_id, session_id))

            # Mark session as ENDED
            cur.execute("UPDATE active_class SET status = 'ENDED' WHERE id = %s", (session_id,))
            conn.commit()
            already_ended = False
        else:
            already_ended = True

        # 3. ALWAYS fetch stats for the report, even if already ended
        cur.execute("SELECT COUNT(*) FROM student_units WHERE unit_id = %s", (unit_id,))
        total_students = cur.fetchone()[0]
        
        cur.execute("SELECT COUNT(*) FROM class_attendance WHERE session_id = %s AND status = 'PRESENT'", (session_id,))
        total_present = cur.fetchone()[0]

        attendance_percentage = round((total_present / total_students * 100), 2) if total_students > 0 else 0
        
        return render_template(
            "class_report.html",
            total_students=total_students,
            total_present=total_present,
            attendance_percentage=attendance_percentage,
            end_time=datetime.now().strftime("%Y-%m-%d %H:%M:%S") if not already_ended else "Finalized Record",
            already_ended=already_ended
        )
    finally:
        cur.close()
        conn.close()


@app.route('/lecturer/view-report', methods=['POST'])
def view_report():
    staff_id = request.form.get('staff_id')
    unit_code = request.form.get('unit_code')
    week_number = request.form.get('week_number')

    conn = get_db_connection()
    cur = conn.cursor()

    # 1. Verify lecturer and unit
    cur.execute("""
        SELECT u.unit_id, u.unit_name, l.lecturer_id 
        FROM units u 
        JOIN lecturers l ON u.lecturer_id = l.lecturer_id 
        WHERE u.unit_code = %s AND l.staff_id = %s
    """, (unit_code, staff_id))
    
    result = cur.fetchone()
    
    if not result:
        cur.close()
        conn.close()
        flash("Invalid Staff ID or Unit Code", "error")
        return redirect(url_for('lecturer_dashboard', section='reports-section'))

    unit_id, unit_name, lecturer_id = result

    # 2. Find the session for that week
    cur.execute("""
        SELECT id FROM active_class 
        WHERE unit_id = %s AND week_number = %s 
        ORDER BY id DESC LIMIT 1
    """, (unit_id, week_number))
    
    session = cur.fetchone()

    if not session:
        cur.close()
        conn.close()
        flash(f"No report found for {unit_code} in Week {week_number}.", "error")
        return redirect(url_for('lecturer_dashboard', section='reports-section'))

    session_id = session[0]

    # 3. Reuse your existing logic to calculate totals
    cur.execute("SELECT COUNT(*) FROM student_units WHERE unit_id = %s", (unit_id,))
    total_students = cur.fetchone()[0]

    cur.execute("""
        SELECT COUNT(*) FROM class_attendance 
        WHERE session_id = %s AND status = 'PRESENT'
    """, (session_id,))
    total_present = cur.fetchone()[0]

    attendance_percentage = round((total_present / total_students * 100), 2) if total_students > 0 else 0
    
    cur.close()
    conn.close()

    return render_template(
        "class_report.html",
        total_students=total_students,
        total_present=total_present,
        attendance_percentage=attendance_percentage,
        end_time="Historical Record",
        already_ended=True
    )


@app.route('/lecturer/start-cat', methods=['POST'])
def start_cat():
    staff_id = request.form['staff_id']
    unit_code = request.form['unit_code']
    cat_num = request.form['assessment_type']

    conn = get_db_connection()
    cur = conn.cursor()

    # Verify Lecturer & Unit
    cur.execute("""
        SELECT u.unit_id, u.unit_name
        FROM units u
        JOIN lecturers l
            ON u.lecturer_id = l.lecturer_id
        WHERE u.unit_code = %s
        AND l.staff_id = %s
    """, (unit_code, staff_id))

    result = cur.fetchone()

    if not result:
        cur.close()
        conn.close()
        flash("Unauthorized or Invalid Unit/Staff ID", "error")
        return redirect(url_for('lecturer_dashboard', section='cat-section'))

    unit_id, unit_name = result

    # Close other active sessions
    cur.execute("""
        UPDATE active_class
        SET status = 'ENDED'
        WHERE status = 'ACTIVE'
    """)

    cur.execute("""UPDATE active_exam SET status = 'ENDED' WHERE status = 'ACTIVE'""")

    # Create CAT session
        # Check if CAT already exists for this unit + CAT number
    cur.execute("""SELECT id, status FROM active_cat WHERE unit_id = %s AND cat_number = %s ORDER BY id DESC LIMIT 1""", (unit_id, cat_num))

    existing_cat = cur.fetchone()

    if existing_cat:
        session_id = existing_cat[0]

        # Re-open existing CAT instead of creating new one
        cur.execute("""UPDATE active_cat SET status = 'ACTIVE'  WHERE id = %s""", (session_id,))

    else:
        # Create new CAT only if it does not exist
        cur.execute("""
            INSERT INTO active_cat (unit_id, lecturer_id, cat_number, status)VALUES (%s, (SELECT lecturer_id FROM lecturers WHERE staff_id = %s),  %s, 'ACTIVE') RETURNING id""", (unit_id, staff_id, cat_num))

        session_id = cur.fetchone()[0]

    # Fetch students
    cur.execute("""SELECT s.name, s.reg_no, s.student_id FROM student_units su JOIN students s ON su.student_id = s.student_id WHERE su.unit_id = %s ORDER BY s.name""", (unit_id,))

    students = cur.fetchall()

    # IMPORTANT: fetch attendance separately
    cur.execute("""SELECT student_id, cat_number, status FROM cat_attendance WHERE session_id IN (SELECT id FROM active_cat WHERE unit_id = %s)""", (unit_id,))

    attendance_records = cur.fetchall()

    conn.commit()
    cur.close()
    conn.close()

    return render_template(
        "cat_session.html",
        students=students,
        unit_name=unit_name,
        unit_code=unit_code,
        session_id=session_id,
        cat_num=cat_num,
        attendance_records=attendance_records
    )


@app.route('/lecturer/end-cat', methods=['POST'])
def end_cat():
    session_id = request.form['session_id']
    conn = get_db_connection()
    cur = conn.cursor()

    try:
        cur.execute("SELECT unit_id, cat_number FROM active_cat WHERE id = %s", (session_id,))
        res = cur.fetchone()
        unit_id, cat_num = res

        cur.execute("UPDATE active_cat SET status = 'ENDED' WHERE id = %s", (session_id,))

        # Mark ABSENT
        cur.execute("""
            INSERT INTO cat_attendance (session_id, student_id, status, time_signed, cat_number)
            SELECT %s, su.student_id, 'ABSENT', NOW(), %s
            FROM student_units su
            WHERE su.unit_id = %s
            AND su.student_id NOT IN (
                SELECT student_id FROM cat_attendance WHERE session_id = %s
            )
        """, (session_id, cat_num, unit_id, session_id))

        conn.commit()

        cur.execute("SELECT COUNT(*) FROM student_units WHERE unit_id = %s", (unit_id,))
        total_students = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM cat_attendance WHERE session_id = %s AND status = 'PRESENT'", (session_id,))
        total_present = cur.fetchone()[0]

        attendance_percentage = round((total_present / total_students * 100), 2) if total_students > 0 else 0
        
        return render_template(
            "cat_report.html",
            total_students=total_students,
            total_present=total_present,
            attendance_percentage=attendance_percentage,
            end_time=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            already_ended=False,
            cat_num=cat_num
        )
    finally:
        cur.close()
        conn.close()


@app.route('/lecturer/view-cat-report', methods=['POST'])
def view_cat_report():
    staff_id = request.form.get('staff_id')
    unit_code = request.form.get('unit_code')
    cat_num = request.form.get('assessment_type')

    conn = get_db_connection()
    cur = conn.cursor()

    #  Verify lecturer and unit
    cur.execute("""
        SELECT u.unit_id, u.unit_name 
        FROM units u 
        JOIN lecturers l ON u.lecturer_id = l.lecturer_id 
        WHERE u.unit_code = %s AND l.staff_id = %s
    """, (unit_code, staff_id))
    
    result = cur.fetchone()
    if not result:
        cur.close()
        conn.close()

        flash("Invalid Staff ID or Unit Code association.", "error")
        return redirect(url_for('lecturer_dashboard', section='cat-section'))
        

    unit_id, unit_name = result

    #  Find the CAT session
    cur.execute("""
        SELECT id FROM active_cat 
        WHERE unit_id = %s AND cat_number = %s 
        ORDER BY id DESC LIMIT 1
    """, (unit_id, cat_num))
    
    session = cur.fetchone()
    if not session:
        cur.close()
        conn.close()
        flash(f"No CAT {cat_num} report found for {unit_code}.", "error")
        return redirect(url_for('lecturer_dashboard', section='cat-reports-section'))

    session_id = session[0]

    #  Calculate CAT Stats
    cur.execute("SELECT COUNT(*) FROM student_units WHERE unit_id = %s", (unit_id,))
    total_students = cur.fetchone()[0]

    cur.execute("""
        SELECT COUNT(*) FROM cat_attendance 
        WHERE session_id = %s AND status = 'PRESENT'
    """, (session_id,))
    total_present = cur.fetchone()[0]

    attendance_percentage = round((total_present / total_students * 100), 2) if total_students > 0 else 0
    
    cur.close()
    conn.close()

    return render_template(
        "cat_report.html",
        total_students=total_students,
        total_present=total_present,
        attendance_percentage=attendance_percentage,
        end_time="Historical CAT Record",
        already_ended=True,
        cat_num=cat_num,
        unit_name=unit_name
    )


@app.route('/lecturer/start-exam', methods=['POST'])
def start_exam():
    staff_id = request.form['staff_id']
    unit_code = request.form['unit_code']
    exam_type = request.form['exam_type']

    conn = get_db_connection()
    cur = conn.cursor()

    # Verify Lecturer + Unit
    cur.execute("""
        SELECT u.unit_id, u.unit_name
        FROM units u
        JOIN lecturers l
            ON u.lecturer_id = l.lecturer_id
        WHERE u.unit_code = %s
        AND l.staff_id = %s
    """, (unit_code, staff_id))

    result = cur.fetchone()

    if not result:
         flash("Unauthorized or Invalid Unit/Staff ID", "error")
         return redirect(url_for('lecturer_dashboard', section='exam-section'))

    unit_id, unit_name = result

    # Close Class and CAT first
    cur.execute("UPDATE active_class SET status = 'ENDED' WHERE status = 'ACTIVE'")
    cur.execute("UPDATE active_cat SET status = 'ENDED' WHERE status = 'ACTIVE'")

    # Create active exam
    cur.execute("""
        INSERT INTO active_exam
        (unit_id, lecturer_id, exam_type, status)
        VALUES (
            %s,
            (SELECT lecturer_id FROM lecturers WHERE staff_id = %s),
            %s,
            'ACTIVE'
        )
        RETURNING id
    """, (unit_id, staff_id, exam_type))

    session_id = cur.fetchone()[0]

    # Fetch registered students
    cur.execute("""
        SELECT
            s.name,
            s.reg_no,
            s.student_id,
            CASE
                WHEN (sf.fee - sf.paid) <= 0 THEN 'Cleared'
                ELSE 'Pending Fee'
            END AS financial_status
        FROM student_units su
        JOIN students s
            ON su.student_id = s.student_id
        LEFT JOIN student_finance sf
            ON s.student_id = sf.student_id
        WHERE su.unit_id = %s
        ORDER BY s.name
    """, (unit_id,))

    students = cur.fetchall()

        # Fetch existing exam attendance records
    cur.execute("""
        SELECT
            student_id,
            exam_type,
            status
        FROM exam_attendance
        WHERE session_id IN (
            SELECT id
            FROM active_exam
            WHERE unit_id = %s
        )
    """, (unit_id,))

    attendance_records = cur.fetchall()

    conn.commit()
    cur.close()
    conn.close()

    return render_template(
        "exam_session.html",
        students=students,
        unit_name=unit_name,
        unit_code=unit_code,
        session_id=session_id,
        attendance_records=attendance_records
    )


@app.route('/lecturer/end-exam', methods=['POST'])
def end_exam():
    session_id = request.form['session_id']

    conn = get_db_connection()
    cur = conn.cursor()

    # Get exam session details INCLUDING exam_type
    cur.execute("""
        SELECT unit_id, exam_type, status
        FROM active_exam
        WHERE id = %s
    """, (session_id,))

    session = cur.fetchone()

    if not session:
        cur.close()
        conn.close()
        flash("Exam Session not found", "error")
        return redirect(url_for('/lecturer/start-exam', section='exam-section'))

    unit_id = session[0]
    exam_type = session[1]
    exam_status = session[2]

    # Check if already ended
    if exam_status == 'ENDED':
        already_ended = True
    else:
        already_ended = False

        # End exam session
        cur.execute("""
            UPDATE active_exam
            SET status = 'ENDED'
            WHERE id = %s
        """, (session_id,))

        # VERY IMPORTANT FIX:
        # Insert ABSENT only for students who did NOT scan for THIS session
        cur.execute("""
            INSERT INTO exam_attendance
            (session_id, student_id, exam_type, status, time_signed)
            SELECT
                %s,
                su.student_id,
                %s,
                'ABSENT',
                NOW()
            FROM student_units su
            WHERE su.unit_id = %s
            AND NOT EXISTS (
                SELECT 1
                FROM exam_attendance ea
                WHERE ea.session_id = %s
                AND ea.student_id = su.student_id
            )
        """, (session_id, exam_type, unit_id, session_id))

        conn.commit()

    # Total students registered
    cur.execute("""
        SELECT COUNT(*)
        FROM student_units
        WHERE unit_id = %s
    """, (unit_id,))
    total_students = cur.fetchone()[0]

    # Total PRESENT students for THIS session only
    cur.execute("""
        SELECT COUNT(*)
        FROM exam_attendance
        WHERE session_id = %s
        AND status = 'PRESENT'
    """, (session_id,))
    total_present = cur.fetchone()[0]

    # Attendance %
    attendance_percentage = 0
    if total_students > 0:
        attendance_percentage = round(
            (total_present / total_students) * 100,
            2
        )

    end_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cur.close()
    conn.close()

    return render_template(
        "exam_report.html",
        total_students=total_students,
        total_present=total_present,
        attendance_percentage=attendance_percentage,
        end_time=end_time,
        already_ended=already_ended
    )


@app.route('/lecturer/view-exam-report', methods=['POST'])
def view_exam_report():
    staff_id = request.form.get('staff_id')
    unit_code = request.form.get('unit_code')
    exam_type = request.form.get('exam_type')

    conn = get_db_connection()
    cur = conn.cursor()

    # 1. Verify lecturer and unit
    cur.execute("""
        SELECT u.unit_id, u.unit_name
        FROM units u
        JOIN lecturers l ON u.lecturer_id = l.lecturer_id
        WHERE u.unit_code = %s AND l.staff_id = %s
    """, (unit_code, staff_id))

    result = cur.fetchone()

    if not result:
        cur.close()
        conn.close()
        flash(f"Invalid Staff ID or Unit Code: {unit_code}", "error")
        return redirect(url_for('lecturer_dashboard', section='exam-section'))

    unit_id, unit_name = result

    # 2. Find the specific exam session
    cur.execute("""
        SELECT ae.id
        FROM active_exam ae
        WHERE ae.unit_id = %s
        AND ae.exam_type = %s
        AND EXISTS (
            SELECT 1
            FROM exam_attendance ea
            WHERE ea.session_id = ae.id
        )
        ORDER BY ae.id DESC
        LIMIT 1
    """, (unit_id, exam_type))

    session = cur.fetchone()

    if not session:
        cur.close()
        conn.close()
        flash(f"No {exam_type} report found for {unit_code}", "error")
        return redirect(url_for('lecturer_dashboard', section='exam-reports-section'))

    session_id = session[0]

    # 3. Calculate stats (Logic remains same)
    cur.execute("SELECT COUNT(*) FROM student_units WHERE unit_id = %s", (unit_id,))
    total_students = cur.fetchone()[0]

    cur.execute("""
        SELECT COUNT(*) FROM exam_attendance
        WHERE session_id = %s AND status = 'PRESENT'
    """, (session_id,))
    total_present = cur.fetchone()[0]

    attendance_percentage = round((total_present / total_students * 100), 2) if total_students > 0 else 0

    cur.close()
    conn.close()

    return render_template(
        "exam_report.html",
        total_students=total_students,
        total_present=total_present,
        attendance_percentage=attendance_percentage,
        end_time="Historical Exam Record",
        already_ended=True,
        unit_code=unit_code,
        exam_type=exam_type
    )


@app.route('/scan-id')
def scan_id_page():
    return render_template('scan_id.html')


@app.route('/scan-barcode', methods=['POST'])
def scan_barcode():
    reg_no = request.form.get('reg_no', '').strip()
    # REQUIRED: You must send session_id and session_type from the frontend scan form
    current_session_id = request.form.get('session_id')
    session_type = request.form.get('session_type') # 'class', 'cat', or 'exam'

    if not reg_no or not current_session_id:
        return jsonify({"status": "error", "message": "Missing Scan Data or Session ID"}), 400

    conn = get_db_connection()
    cur = conn.cursor()

    try:
        # 1. Identify Student
        cur.execute("SELECT student_id, name FROM students WHERE TRIM(reg_no) ILIKE TRIM(%s)", (reg_no,))
        student = cur.fetchone()
        if not student:
            return jsonify({"status": "error", "message": f"ID {reg_no} not found"}), 404

        student_id, student_name = student

        # 2. Process based on the specific session open on the lecturer's screen
        if session_type == 'exam':
            cur.execute("SELECT unit_id, exam_type FROM active_exam WHERE id = %s AND status = 'ACTIVE'", (current_session_id,))
            session_data = cur.fetchone()
            if not session_data:
                return jsonify({"status": "error", "message": "Exam session is not active"}), 400
            
            unit_id, exam_type = session_data
            
            # Check Unit Registration
            cur.execute("SELECT 1 FROM student_units WHERE student_id = %s AND unit_id = %s", (student_id, unit_id))
            if not cur.fetchone():
                return jsonify({"status": "error", "message": "Not registered for this unit"}), 403

            # Financial Check for Normal Exams
            if exam_type.lower() == "normal":
                cur.execute("SELECT (fee - paid) FROM student_finance WHERE student_id = %s", (student_id,))
                finance = cur.fetchone()
                if finance and finance[0] > 0:
                    return jsonify({"status": "error", "message": f"Financial block: Balance {finance[0]}"}), 403

            # Duplicate Check within THIS session
            cur.execute("SELECT 1 FROM exam_attendance WHERE student_id = %s AND session_id = %s", (student_id, current_session_id))
            if cur.fetchone():
                return jsonify({"status": "info", "message": f"{student_name} already signed in"})

            cur.execute("INSERT INTO exam_attendance (session_id, student_id, exam_type, status, time_signed) VALUES (%s, %s, %s, 'PRESENT', NOW())", 
                       (current_session_id, student_id, exam_type))

        elif session_type == 'cat':
            cur.execute("SELECT unit_id, cat_number FROM active_cat WHERE id = %s AND status = 'ACTIVE'", (current_session_id,))
            session_data = cur.fetchone()
            if not session_data:
                return jsonify({"status": "error", "message": "CAT session is not active"}), 400
            
            unit_id, cat_num = session_data
            
            cur.execute("SELECT 1 FROM student_units WHERE student_id = %s AND unit_id = %s", (student_id, unit_id))
            if not cur.fetchone():
                return jsonify({"status": "error", "message": "Not registered for this unit"}), 403

            cur.execute("SELECT 1 FROM cat_attendance WHERE student_id = %s AND session_id = %s", (student_id, current_session_id))
            if cur.fetchone():
                return jsonify({"status": "info", "message": f"{student_name} already signed for CAT {cat_num}"})

            cur.execute("INSERT INTO cat_attendance (session_id, student_id, status, time_signed, cat_number) VALUES (%s, %s, 'PRESENT', NOW(), %s)", 
                       (current_session_id, student_id, cat_num))

        elif session_type == 'class':
            cur.execute("SELECT unit_id, week_number FROM active_class WHERE id = %s AND status = 'ACTIVE'", (current_session_id,))
            session_data = cur.fetchone()
            if not session_data:
                return jsonify({"status": "error", "message": "Class session is not active"}), 400
            
            unit_id, week_no = session_data
            
            cur.execute("SELECT 1 FROM student_units WHERE student_id = %s AND unit_id = %s", (student_id, unit_id))
            if not cur.fetchone():
                return jsonify({"status": "error", "message": "Not registered for this unit"}), 403

            cur.execute("SELECT 1 FROM class_attendance WHERE student_id = %s AND session_id = %s", (student_id, current_session_id))
            if cur.fetchone():
                return jsonify({"status": "info", "message": f"{student_name} already signed for Week {week_no}"})

            cur.execute("INSERT INTO class_attendance (session_id, student_id, status, time_signed, week_number) VALUES (%s, %s, 'PRESENT', NOW(), %s)", 
                       (current_session_id, student_id, week_no))

        conn.commit()
        return jsonify({"status": "success", "message": f"✔ {student_name} marked PRESENT"})

    except Exception as e:
        conn.rollback()
        return jsonify({"status": "error", "message": f"Database error: {str(e)}"}), 500
    finally:
        cur.close()
        conn.close()


@app.route('/api/get-session-attendance/<session_type>/<int:session_id>')
def get_session_attendance(session_type, session_id):
    conn = get_db_connection()
    cur = conn.cursor()

    if session_type == "class":
        cur.execute("""
            SELECT student_id, week_number, status
            FROM class_attendance
            WHERE session_id = %s
        """, (session_id,))

    elif session_type == "cat":
        cur.execute("""
            SELECT student_id, cat_number, status
            FROM cat_attendance
            WHERE session_id = %s
        """, (session_id,))

    elif session_type == "exam":
        cur.execute("""
            SELECT student_id, exam_type, status
            FROM exam_attendance
            WHERE session_id = %s
        """, (session_id,))

    else:
        cur.close()
        conn.close()
        return jsonify([])

    records = cur.fetchall()

    cur.close()
    conn.close()

    return jsonify(records)


if __name__ == '__main__':
    app.run(debug=True)