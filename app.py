import mysql.connector
from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
import os
from datetime import datetime, timedelta
import uuid
from functools import wraps 

# ==============================================================================
# 1. FLASK APP SETUP & CONFIGURATION
# ==============================================================================
app = Flask(__name__)
# IMPORTANT: Replace 'your_secret_key' with a long, random string!
app.secret_key = os.environ.get('SECRET_KEY', 'your_secret_key_needs_to_be_secure')

# Database connection details (Replace with your actual credentials)
DB_CONFIG = {
    'user': 'root',
    'password': '', # Ensure this is correct for your setup
    'host': 'localhost', 
    'database': 'railway_db'
}

# Define the maximum capacity for a train (used for UI representation)
DEFAULT_MAX_CAPACITY = 100 

def get_db_connection():
    """Establishes a connection to the MySQL database."""
    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        return conn
    except mysql.connector.Error as err:
        print(f"Database connection error: {err}")
        return None

# ==============================================================================
# 2. HELPER FUNCTIONS 
# ==============================================================================

def is_admin_logged_in():
    """Checks if the 'is_admin' key is true in the session."""
    return session.get('is_admin', False)

# LOGIN REQUIRED DECORATOR
def login_required(f):
    """Decorator to protect admin routes."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not is_admin_logged_in():
            flash("You must be logged in as an administrator to access this page.", 'warning')
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated_function

def get_admin_count():
    """Checks how many admin users exist in the database."""
    conn = get_db_connection()
    if conn is None: return 0
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM Admin_Users")
        count = cursor.fetchone()[0]
        cursor.close()
        return count
    except mysql.connector.Error as err:
        print(f"Error checking admin count: {err}")
        return 0
    finally:
        if conn and conn.is_connected():
             conn.close()

def get_stations_for_dropdowns():
    """Fetches all stations for use in search and schedule dropdowns."""
    conn = get_db_connection()
    stations = []
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT station_id, station_name, city FROM Stations ORDER BY station_name")
            stations = cursor.fetchall()
            cursor.close()
        finally:
            if conn and conn.is_connected():
                conn.close()
    return stations

def get_user_bookings_by_id(identifier):
    """Fetches bookings for a specific user based on CNIC or Mobile Number."""
    conn = get_db_connection()
    bookings = []
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            # Search by either CNIC or Mobile Number provided by the user
            sql = """
            SELECT B.booking_detail_id, B.passenger_name, B.seat_number, 
                   B.price_paid, T.booking_date AS travel_date, T.transaction_id,
                   Tr.train_name, Src.station_name AS source, Dest.station_name AS destination
            FROM Bookings B
            JOIN Transactions T ON B.transaction_id = T.transaction_id
            JOIN Schedules S ON T.schedule_id = S.schedule_id
            JOIN Trains Tr ON S.train_id = Tr.train_id
            JOIN Stations Src ON S.source_station_id = Src.station_id
            JOIN Stations Dest ON S.destination_station_id = Dest.station_id
            WHERE B.cnic = %s OR B.mobile_number = %s
            ORDER BY T.booking_date DESC
            """
            cursor.execute(sql, (identifier, identifier))
            bookings = cursor.fetchall()
            
            for b in bookings:
                b['price_paid'] = float(b['price_paid'] or 0.0)
                if isinstance(b['travel_date'], (datetime, datetime.date)):
                    b['travel_date'] = b['travel_date'].strftime('%Y-%m-%d')
            cursor.close()
        finally:
            if conn and conn.is_connected():
                conn.close()
    return bookings


# ----------------------------------------------------------------------
# BOOKING HELPER FUNCTIONS (MULTI-SEAT LOGIC)
# ----------------------------------------------------------------------

# Add travel_date parameter to filter bookings
def get_booked_seats(schedule_id, travel_date):
    """Fetches a list of booked seat numbers for a specific schedule AND date."""
    conn = get_db_connection()
    booked_seats = []
    if conn:
        try:
            cursor = conn.cursor()
            sql = """
            SELECT B.seat_number 
            FROM Bookings B
            JOIN Transactions T ON B.transaction_id = T.transaction_id
            WHERE T.schedule_id = %s 
              AND DATE(T.booking_date) = %s  -- CRITICAL FIX: Filter by the date
            """
            cursor.execute(sql, (schedule_id, travel_date)) 
            booked_seats = [row[0] for row in cursor.fetchall()]
            cursor.close()
        except mysql.connector.Error as err:
            print(f"Error fetching booked seats: {err}")
        finally:
            if conn and conn.is_connected():
                conn.close()
    return booked_seats

# Add travel_date parameter to record the actual date of travel
def create_new_booking(schedule_id, total_price, passenger_data, travel_date):
    """Inserts a new transaction and related seat bookings, recording the travel date."""
    conn = get_db_connection()
    if conn is None: return False, "Database connection failed."
    
    user_identifier = session.get('admin_user', 'GUEST-' + str(uuid.uuid4())[:8])
    transaction_id = None
    
    try:
        cursor = conn.cursor()
        conn.start_transaction()

        # Insert the travel_date into the transaction's booking_date column
        sql_transaction = "INSERT INTO Transactions (schedule_id, user_identifier, total_price, booking_date) VALUES (%s, %s, %s, %s)"
        cursor.execute(sql_transaction, (schedule_id, user_identifier, total_price, travel_date)) 
        transaction_id = cursor.lastrowid
        
        sql_booking = "INSERT INTO Bookings (transaction_id, seat_number, price_paid, passenger_name, cnic, mobile_number) VALUES (%s, %s, %s, %s, %s, %s)"
        booking_records = []
        for data in passenger_data:
            booking_records.append((transaction_id, data['seat_number'], data['price'], data['name'], data['cnic'], data['mobile']))

        cursor.executemany(sql_booking, booking_records)
        
        conn.commit()
        return True, f"Booking confirmed! Transaction ID: {transaction_id}. Seats booked: {len(passenger_data)}."
        
    except mysql.connector.Error as err:
        conn.rollback()
        print(f"Database Error during booking: {err}")
        if err.errno == 1062:
             return False, "One or more of the selected seats were just booked by another user. Please re-select."
        return False, f"Database Error during booking: {err}"
    finally:
        if conn and conn.is_connected():
            cursor.close()
            conn.close()

# ----------------------------------------------------------------------
# ADMIN DATABASE INTERACTIONS 
# ----------------------------------------------------------------------

def add_new_admin(username, email, password):
    """Creates the very first admin user."""
    conn = get_db_connection()
    if conn is None: return False, "Database connection failed."

    password_hash = generate_password_hash(password)
    sql = "INSERT INTO Admin_Users (username, email, password_hash, user_status) VALUES (%s, %s, %s, 'Active')"
    
    try:
        cursor = conn.cursor()
        cursor.execute(sql, (username, email, password_hash))
        conn.commit()
        return True, "Admin account created successfully."
    except mysql.connector.Error as err:
        conn.rollback()
        return False, f"Database Error: {err}"
    finally:
        if conn and conn.is_connected():
            conn.close()

def add_train_to_db(train_number, train_name, capacity):
    """Adds a new train to the Trains table."""
    conn = get_db_connection()
    if conn is None: return False, "Database connection failed."
    
    sql = "INSERT INTO Trains (train_number, train_name, capacity) VALUES (%s, %s, %s)"
    
    try:
        cursor = conn.cursor()
        cursor.execute(sql, (train_number, train_name, capacity))
        conn.commit()
        return True, "Train added successfully."
    except mysql.connector.Error as err:
        conn.rollback()
        return False, f"Database Error: {err}"
    finally:
        if conn and conn.is_connected():
            conn.close()

def add_schedule_to_db(train_id, source_id, dest_id, dep_time, arr_time, price):
    """Adds a new schedule to the Schedules table."""
    conn = get_db_connection()
    if conn is None: return False, "Database connection failed."
    
    sql = """
    INSERT INTO Schedules 
    (train_id, source_station_id, destination_station_id, departure_time, arrival_time, base_price) 
    VALUES (%s, %s, %s, %s, %s, %s)
    """
    
    try:
        cursor = conn.cursor()
        cursor.execute(sql, (train_id, source_id, dest_id, dep_time, arr_time, price))
        conn.commit()
        return True, "Schedule added successfully."
    except mysql.connector.Error as err:
        conn.rollback()
        return False, f"Database Error: {err}"
    finally:
        if conn and conn.is_connected():
            conn.close()

def get_all_schedules():
    """Fetches all existing schedules."""
    conn = get_db_connection()
    if conn is None: return []

    schedules = []
    try:
        cursor = conn.cursor(dictionary=True)
        sql = """
        SELECT 
            S.schedule_id, T.train_name, T.train_number, T.capacity,
            S.source_station_id, S.destination_station_id, 
            Src.station_name AS source_name, Dest.station_name AS destination_name,
            S.departure_time, S.arrival_time, S.base_price
        FROM Schedules S
        JOIN Trains T ON S.train_id = T.train_id
        JOIN Stations Src ON S.source_station_id = Src.station_id
        JOIN Stations Dest ON S.destination_station_id = Dest.station_id
        ORDER BY T.train_name, S.departure_time
        """
        cursor.execute(sql)
        schedules = cursor.fetchall()
        cursor.close()
    except mysql.connector.Error as err:
        print(f"Error fetching all schedules: {err}")
    finally:
        if conn and conn.is_connected():
            conn.close()

    for schedule in schedules:
        schedule['base_price'] = float(schedule.get('base_price') or 0.0)
        for key in ['departure_time', 'arrival_time']:
            time_value = schedule.get(key)
            if isinstance(time_value, (datetime, timedelta)):
                schedule[key] = str(time_value) 

        # Default count for admin dashboard list display (not date-specific)
        schedule['booked_seats_count'] = 0
        schedule['available_seats_count'] = (schedule['capacity'] or DEFAULT_MAX_CAPACITY)
    
    return schedules

def delete_schedule_from_db(schedule_id):
    """
    Deletes a schedule, including related Bookings and Transactions.
    """
    conn = get_db_connection()
    if conn is None: return False, "Database connection failed."

    sql_bookings = "DELETE B FROM Bookings B JOIN Transactions T ON B.transaction_id = T.transaction_id WHERE T.schedule_id = %s"
    sql_transactions = "DELETE FROM Transactions WHERE schedule_id = %s"
    sql_schedule = "DELETE FROM Schedules WHERE schedule_id = %s"
    
    try:
        cursor = conn.cursor()
        conn.start_transaction()
        
        # Note: Order matters for foreign key constraints!
        cursor.execute(sql_bookings, (schedule_id,))
        cursor.execute(sql_transactions, (schedule_id,))
        cursor.execute(sql_schedule, (schedule_id,))
        
        conn.commit()
        return True, "Schedule and associated bookings/transactions deleted successfully."
    except mysql.connector.Error as err:
        conn.rollback()
        if err.errno == 1451:
            return False, "Cannot delete schedule: Please ensure all related tables allow cascading deletes or delete manually."
        return False, f"Database Error: {err}"
    finally:
        if conn and conn.is_connected():
            conn.close()

# ----------------------------------------------------------------------
# REPORTING DATA FETCH FUNCTIONS
# ----------------------------------------------------------------------

def get_all_bookings_data():
    """Fetches comprehensive data for all individual seat bookings."""
    conn = get_db_connection()
    bookings = []
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            sql = """
            SELECT B.booking_detail_id AS booking_id, B.passenger_name AS username, 
                   B.cnic, CONCAT(Tr.train_name, ' (', Tr.train_number, ')') AS train_display,
                   B.seat_number, T.booking_date AS travel_date, -- Display as travel date
                   B.price_paid AS total_price, T.booking_status
            FROM Bookings B
            JOIN Transactions T ON B.transaction_id = T.transaction_id
            JOIN Schedules S ON T.schedule_id = S.schedule_id
            JOIN Trains Tr ON S.train_id = Tr.train_id
            ORDER BY T.booking_date DESC
            """
            cursor.execute(sql)
            bookings = cursor.fetchall()
            cursor.close()
            for booking in bookings:
                booking['total_price'] = float(booking.get('total_price') or 0.0)
                if isinstance(booking['travel_date'], datetime):
                    booking['travel_date'] = booking['travel_date'].strftime('%Y-%m-%d')
        except mysql.connector.Error as err:
            print(f"Error fetching all bookings data: {err}")
            raise
        finally:
            if conn and conn.is_connected():
                conn.close()
    return bookings

def get_all_users_data():
    """Fetches data for all admin and generic users."""
    conn = get_db_connection()
    users = []
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            sql_admin = "SELECT admin_id AS id, username, email, 'Admin' AS role, user_status AS status, NULL AS last_active FROM Admin_Users"
            cursor.execute(sql_admin)
            admin_users = cursor.fetchall()
            
            sql_generic = """
            SELECT NULL AS id, user_identifier AS username, NULL AS email, 'Generic' AS role, 'Active' AS status, MAX(booking_date) AS last_active
            FROM Transactions
            WHERE user_identifier NOT IN (SELECT username FROM Admin_Users) AND user_identifier NOT LIKE 'GUEST-%'
            GROUP BY user_identifier
            """
            cursor.execute(sql_generic)
            generic_users = cursor.fetchall()
            
            users = admin_users + generic_users
            cursor.close()
        except mysql.connector.Error as err:
            print(f"Error fetching user data: {err}")
            raise
        finally:
            if conn and conn.is_connected():
                conn.close()
    return users

def get_revenue_data():
    """Calculates total revenue and identifies top profitable routes."""
    conn = get_db_connection()
    report_data = {'total_revenue': 0.0, 'top_routes': []}
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            
            query_revenue = "SELECT SUM(total_price) AS total_revenue FROM Transactions"
            cursor.execute(query_revenue)
            total_revenue = cursor.fetchone().get('total_revenue')
            report_data['total_revenue'] = float(total_revenue) if total_revenue else 0.0
            
            query_top_routes = """
            SELECT Tr.train_name, SUM(T.total_price) AS route_revenue
            FROM Transactions T
            JOIN Schedules S ON T.schedule_id = S.schedule_id
            JOIN Trains Tr ON S.train_id = Tr.train_id
            GROUP BY Tr.train_name
            ORDER BY route_revenue DESC
            LIMIT 5
            """
            cursor.execute(query_top_routes)
            report_data['top_routes'] = cursor.fetchall()
            
            for route in report_data['top_routes']:
                route['route_revenue'] = float(route.get('route_revenue') or 0.0)

            cursor.close()
        except mysql.connector.Error as err:
            print(f"Error generating revenue report: {err}")
            raise
        finally:
            if conn and conn.is_connected():
                conn.close()
    return report_data

def get_station_and_schedule_inventory():
    """Fetches all stations and schedules."""
    conn = get_db_connection()
    inventory = {'stations': [], 'schedules': []}
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            
            query_stations = "SELECT station_id, station_name, city FROM Stations ORDER BY station_name"
            cursor.execute(query_stations)
            inventory['stations'] = cursor.fetchall()
            
            query_schedules = """
            SELECT Sch.schedule_id, T.train_name, S1.station_name AS source, S2.station_name AS destination, 
                   Sch.departure_time, Sch.arrival_time, Sch.base_price
            FROM Schedules Sch
            JOIN Trains T ON Sch.train_id = T.train_id
            JOIN Stations S1 ON Sch.source_station_id = S1.station_id
            JOIN Stations S2 ON Sch.destination_station_id = S2.station_id
            """
            cursor.execute(query_schedules)
            inventory['schedules'] = cursor.fetchall()
            
            for schedule in inventory['schedules']:
                schedule['base_price'] = float(schedule.get('base_price') or 0.0)
                for key in ['departure_time', 'arrival_time']:
                    time_value = schedule.get(key)
                    if isinstance(time_value, (datetime, timedelta)):
                        schedule[key] = str(time_value) 
            
            cursor.close()
        except mysql.connector.Error as err:
            print(f"Error fetching inventory data: {err}")
            raise
        finally:
            if conn and conn.is_connected():
                conn.close()
    return inventory

# ----------------------------------------------------------------------
# PASSWORD RESET DATABASE LOGIC 
# ----------------------------------------------------------------------

def save_reset_token(email, token, expiration):
    """Saves the unique reset token and its expiration time to the admin user."""
    conn = get_db_connection()
    if conn is None: return False
    
    expiration_str = expiration.strftime('%Y-%m-%d %H:%M:%S') 
    sql = "UPDATE Admin_Users SET reset_token = %s, token_expiration = %s WHERE email = %s"
    try:
        cursor = conn.cursor()
        cursor.execute(sql, (token, expiration_str, email)) 
        conn.commit()
        return cursor.rowcount > 0
    except mysql.connector.Error as err:
        print(f"Error saving reset token: {err}")
        return False
    finally:
        if conn and conn.is_connected():
            conn.close()

def find_admin_by_token(token):
    """Finds an admin user by a valid, unexpired reset token."""
    conn = get_db_connection()
    if conn is None: return None
    
    sql = "SELECT username, email FROM Admin_Users WHERE reset_token = %s AND token_expiration > %s"
    current_time = datetime.now()
    
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(sql, (token, current_time))
        admin = cursor.fetchone()
        return admin
    except mysql.connector.Error as err:
        print(f"Error finding admin by token: {err}")
        return None
    finally:
        if conn and conn.is_connected():
            conn.close()

def update_admin_password(token, new_password):
    """Updates the admin's password and clears the reset token/expiration."""
    conn = get_db_connection()
    if conn is None: return False
    
    password_hash = generate_password_hash(new_password)
    
    sql = """
    UPDATE Admin_Users 
    SET password_hash = %s, reset_token = NULL, token_expiration = NULL 
    WHERE reset_token = %s
    """
    
    try:
        cursor = conn.cursor()
        cursor.execute(sql, (password_hash, token))
        conn.commit()
        return cursor.rowcount > 0
    except mysql.connector.Error as err:
        print(f"Error updating password: {err}")
        return False
    finally:
        if conn and conn.is_connected():
            conn.close()

def send_reset_email(email, reset_link):
    """PLACEHOLDER FUNCTION for email sending."""
    print("-------------------------------------------------------")
    print(f"EMAIL SIMULATION: Sending reset link to {email}")
    print(f"Reset Link: {reset_link}")
    print("-------------------------------------------------------")
    return True

# ==============================================================================
# 3. PUBLIC ROUTES
# ==============================================================================

@app.route('/')
def home():
    """Renders the main public search page."""
    stations = get_stations_for_dropdowns()
    search_results = session.pop('search_results', None)
    search_date = session.pop('search_date', None)
    
    if search_results is None:
        search_results = []
    
    # Sanitize search_results for the template render
    for result in search_results:
        price = result.get('base_price')
        if isinstance(price, str):
            try:
                result['base_price'] = float(price)
            except (ValueError, TypeError):
                result['base_price'] = 0.0 
        elif price is None:
            result['base_price'] = 0.0

    return render_template('home.html', 
                            stations=stations, 
                            search_results=search_results, 
                            search_date=search_date)

@app.route('/search', methods=['POST'])
def search_trains():
    """Handles train search requests."""
    source_id = request.form.get('source_station')
    destination_id = request.form.get('destination_station')
    travel_date = request.form.get('travel_date') # Keep track of date

    if source_id == destination_id:
        flash("Source and Destination stations cannot be the same.", 'error')
        return redirect(url_for('home'))
        
    if not travel_date:
        flash("Please select a travel date.", 'error')
        return redirect(url_for('home'))

    all_schedules = get_all_schedules() 
    
    search_results = [
        s for s in all_schedules if str(s.get('source_station_id')) == source_id and str(s.get('destination_station_id')) == destination_id
    ]

    # For the search results list, calculate available seats based on the selected date
    for schedule in search_results:
        booked = get_booked_seats(schedule['schedule_id'], travel_date)
        capacity = schedule['capacity'] or DEFAULT_MAX_CAPACITY
        schedule['booked_seats_count'] = len(booked)
        schedule['available_seats_count'] = capacity - len(booked)

    flash(f"Found **{len(search_results)}** trains for your route.", 'success')

    session['search_results'] = search_results 
    session['search_date'] = travel_date

    return redirect(url_for('home'))

@app.route('/book/seat_selection/<int:schedule_id>', methods=['GET'])
def seat_selection(schedule_id):
    """
    Fetches seat data and renders the booking modal HTML content.
    """
    # Retrieve the travel_date from the query parameters
    travel_date = request.args.get('travel_date') 
    
    if not travel_date:
        return jsonify({'error': 'Travel date is missing from the request. Please search again.'}), 400

    # Pass the travel_date to the booking helper function
    booked_seats = get_booked_seats(schedule_id, travel_date)
    
    conn = get_db_connection()
    base_price = None
    schedule_details = {}
    train_capacity = DEFAULT_MAX_CAPACITY
    
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            sql = """
                SELECT S.base_price, T.capacity, T.train_name,
                       Src.station_name AS source_name, Dest.station_name AS destination_name,
                       S.departure_time, S.arrival_time
                FROM Schedules S 
                JOIN Trains T ON S.train_id = T.train_id 
                JOIN Stations Src ON S.source_station_id = Src.station_id
                JOIN Stations Dest ON S.destination_station_id = Dest.station_id
                WHERE schedule_id = %s
            """
            cursor.execute(sql, (schedule_id,))
            result = cursor.fetchone()
            if result:
                base_price = float(result['base_price']) if result['base_price'] is not None else 0.0
                schedule_details = result
                train_capacity = result['capacity'] if result['capacity'] is not None else DEFAULT_MAX_CAPACITY 
            cursor.close()
        except mysql.connector.Error as err:
            print(f"Error fetching price/capacity: {err}")
            return jsonify({'error': 'Could not fetch schedule details.'}), 500
        finally:
            if conn and conn.is_connected():
                conn.close()
    
    if base_price is None or base_price == 0.0:
        return jsonify({'error': 'Schedule not found or base price is missing.'}), 404

    total_seats = [f"S{i+1}" for i in range(train_capacity)]
    
    context = {
        'schedule_id': schedule_id,
        'base_price': base_price,
        'booked_seats': booked_seats,
        'total_seats': total_seats,
        'total_capacity': train_capacity,
        'schedule_details': schedule_details,
        'travel_date': travel_date # Pass date for booking form submission
    }
    
    return render_template('_booking_modal.html', **context)


@app.route('/book/complete', methods=['POST'])
def complete_booking():
    """Handles the final booking submission for one or more seats."""
    try:
        schedule_id = int(request.form.get('schedule_id'))
        # Retrieve travel date from form
        travel_date_str = request.form.get('travel_date') 
        
        if not travel_date_str:
            flash("Missing travel date information. Please try searching again.", 'error')
            return redirect(url_for('home'))
        
        # SERVER-SIDE DATE VALIDATION (CRITICAL SECURITY CHECK)
        try:
            # Convert the submitted string to a date object for comparison
            travel_date_obj = datetime.strptime(travel_date_str, '%Y-%m-%d').date()
            today = datetime.now().date()
            
            # Check if the travel date is in the past
            if travel_date_obj < today:
                flash("Booking failed: You cannot book seats for a past date.", 'error')
                return redirect(url_for('home'))

        except ValueError:
            # Handle cases where the date string format is wrong (e.g., manipulated input)
            flash("Booking failed: Invalid date format provided.", 'error')
            return redirect(url_for('home'))
        # -------------------------------------------------------------
            
        passenger_data = []
        calculated_total_price = 0.0
        i = 0

        while True:
            seat_number = request.form.get(f'seat_number_{i}')
            
            if not seat_number:
                break
                
            price_str = request.form.get(f'price_{i}', '0.0')
            try:
                price = float(price_str)
            except ValueError:
                flash(f"Invalid price submitted for seat {seat_number}.", 'error')
                return redirect(url_for('home'))

            data = {
                'seat_number': seat_number,
                'price': price,
                'name': request.form.get(f'passenger_name_{i}'),
                'cnic': request.form.get(f'cnic_{i}'),
                'mobile': request.form.get(f'mobile_number_{i}')
            }
            
            if not all([data['name'], data['cnic'], data['mobile']]):
                flash(f"Missing required details for passenger on seat **{seat_number}**. Please complete all fields.", 'error')
                return redirect(url_for('home'))
                
            passenger_data.append(data)
            calculated_total_price += price
            i += 1
            
        if not passenger_data:
            flash("No seats were selected for booking. Please select at least one seat.", 'error')
            return redirect(url_for('home'))

    except ValueError:
        flash("Invalid schedule ID provided for booking.", 'error')
        return redirect(url_for('home'))
    except Exception as e:
        flash(f"An unexpected error occurred: {e}", 'error')
        return redirect(url_for('home'))

    success, message = create_new_booking(schedule_id, calculated_total_price, passenger_data, travel_date_str)

    if success:
        flash(f"Booking confirmed! **{len(passenger_data)}** seats booked successfully for travel on **{travel_date_str}** for a total price of PKR {calculated_total_price:.0f}.", 'success')
    else:
        flash(f"Booking failed. Reason: {message}", 'error')

    return redirect(url_for('home'))


@app.route('/my_bookings', methods=['GET', 'POST'])
def my_bookings():
    """Allows users to search and view their own bookings."""
    user_bookings = []
    search_query = None
    
    if request.method == 'POST':
        search_query = request.form.get('identifier') # This would be CNIC or Mobile
        if search_query:
            user_bookings = get_user_bookings_by_id(search_query)
            if not user_bookings:
                flash("No bookings found for the provided details.", "info")
        else:
            flash("Please enter your CNIC or Mobile Number.", "warning")
            
    return render_template('my_bookings.html', bookings=user_bookings, query=search_query)


# ==============================================================================
# 4. ADMIN AUTHENTICATION & RESTRICTED ROUTES
# ==============================================================================

@app.route('/admin/setup', methods=['GET', 'POST'])
def admin_setup():
    """Route for creating the initial administrator account."""
    if get_admin_count() > 0:
        flash("Admin account already exists. Please login.", 'warning')
        return redirect(url_for('admin_login'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')

        if not all([username, email, password, confirm_password]):
            flash("All fields are required.", 'error')
            return render_template('admin_setup.html')

        if password != confirm_password:
            flash("Passwords do not match.", 'error')
            return render_template('admin_setup.html')
        
        success, message = add_new_admin(username, email, password)

        if success:
            flash(f"Success! {message} Please log in now.", 'success')
            return redirect(url_for('admin_login'))
        else:
            flash(f"Setup failed: {message}", 'error')
            return render_template('admin_setup.html')

    return render_template('admin_setup.html')

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    """Admin login route."""
    if get_admin_count() == 0:
        return redirect(url_for('admin_setup'))
    
    if request.method == 'POST':
        identifier = request.form.get('identifier')
        password = request.form.get('password')
        
        conn = get_db_connection()
        if conn is None:
            flash("Database error during login. Please try again later.", 'error')
            return render_template('admin_login.html')

        admin = None
        try:
            cursor = conn.cursor(dictionary=True)
            sql = "SELECT admin_id, username, email, password_hash, user_status FROM Admin_Users WHERE username = %s OR email = %s"
            cursor.execute(sql, (identifier, identifier))
            admin = cursor.fetchone()
            cursor.close()
        finally:
            if conn and conn.is_connected():
                conn.close()

        if admin:
            if admin['user_status'] == 'Inactive':
                flash("Your account is currently inactive. Please contact system support.", 'error')
                return render_template('admin_login.html')

            if check_password_hash(admin['password_hash'], password):
                # Store admin_id in session for security checks (e.g., self-deactivation)
                session['is_admin'] = True
                session['admin_user'] = admin['username']
                session['admin_email'] = admin['email'] 
                session['admin_id'] = admin['admin_id'] 
                flash(f"Welcome back, {admin['username']}!", 'success')
                return redirect(url_for('admin_dashboard'))
            else:
                flash("Invalid username/email or password.", 'error')
        else:
             flash("Invalid username/email or password.", 'error')

    return render_template('admin_login.html')

@app.route('/logout')
def logout():
    """Logs the admin out and clears the session."""
    session.pop('is_admin', None)
    session.pop('admin_user', None)
    session.pop('admin_email', None)
    session.pop('admin_id', None) # Clear admin ID
    flash("You have been logged out.", 'success')
    return redirect(url_for('home'))

## 4.1. Password Reset Routes

@app.route('/admin/forgot_password', methods=['GET', 'POST'])
def forgot_password_request():
    """Handles the request to send a password reset link."""
    if request.method == 'POST':
        email = request.form.get('email')
        
        conn = get_db_connection()
        admin = None
        if conn:
            try:
                cursor = conn.cursor(dictionary=True)
                sql = "SELECT email FROM Admin_Users WHERE email = %s"
                cursor.execute(sql, (email,))
                admin = cursor.fetchone()
            finally:
                if conn and conn.is_connected():
                    conn.close()

        if admin:
            token = str(uuid.uuid4())
            expiration = datetime.now() + timedelta(hours=1)
            
            if save_reset_token(email, token, expiration):
                reset_link = url_for('reset_password', token=token, _external=True)
                send_reset_email(email, reset_link) # Placeholder function call
                
                flash("A password reset link has been sent to your email address (check console output for link).", 'success')
                return redirect(url_for('admin_login'))
            else:
                flash("Failed to generate reset token. Database error.", 'error')
        else:
            # Security measure: Flash a success message even if the email doesn't exist
            flash("If the email is registered, a password reset link has been sent.", 'info')
            return redirect(url_for('admin_login'))

    return render_template('admin_forgot_password.html')

@app.route('/admin/reset_password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    """Handles the password change form submitted via the reset link."""
    
    admin = find_admin_by_token(token)
    
    if not admin:
        flash("The password reset link is invalid or has expired.", 'error')
        return redirect(url_for('admin_login'))

    if request.method == 'POST':
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')

        if password != confirm_password:
            flash("Passwords do not match.", 'error')
            return render_template('admin_reset_password.html', token=token)
            
        if len(password) < 8:
            flash("Password must be at least 8 characters long.", 'error')
            return render_template('admin_reset_password.html', token=token)

        if update_admin_password(token, password):
            flash("Your password has been successfully reset. Please log in.", 'success')
            return redirect(url_for('admin_login'))
        else:
            flash("Failed to update password. Please try again.", 'error')
            return render_template('admin_reset_password.html', token=token)
            
    return render_template('admin_reset_password.html', token=token)

# ==============================================================================
# 5. ADMIN MANAGEMENT & INVENTORY ROUTES
# ==============================================================================

## 5.1. User Management Actions

@app.route('/admin/users/activate/<int:user_id>')
@login_required
def activate_user(user_id):
    """Handles activating an Inactive Admin user."""
    conn = get_db_connection()
    if conn is None:
        flash("Database connection failed.", 'error')
        return redirect(url_for('user_management'))
        
    try:
        cursor = conn.cursor()
        update_query = "UPDATE Admin_Users SET user_status = 'Active' WHERE admin_id = %s" 
        
        cursor.execute(update_query, (user_id,))
        conn.commit()
        
        if cursor.rowcount > 0:
            flash('Admin user activated successfully.', 'success')
        else:
            flash('User not found or already active.', 'info')
            
    except Exception as e:
        print(f"Error activating user: {e}")
        flash(f'Error activating user: {e}', 'error')
    finally:
        if conn and conn.is_connected():
            conn.close()
    
    return redirect(url_for('user_management'))


@app.route('/admin/users/deactivate/<int:user_id>')
@login_required
def deactivate_user(user_id):
    """Handles deactivating an Active Admin user."""
    
    # Prevent admin from deactivating themselves
    if user_id == session.get('admin_id'): 
         flash("You cannot deactivate your own account while logged in.", 'error')
         return redirect(url_for('user_management'))

    conn = get_db_connection()
    if conn is None:
        flash("Database connection failed.", 'error')
        return redirect(url_for('user_management'))
        
    try:
        cursor = conn.cursor()

        update_query = "UPDATE Admin_Users SET user_status = 'Inactive' WHERE admin_id = %s" 
        
        cursor.execute(update_query, (user_id,))
        conn.commit()
        
        if cursor.rowcount > 0:
            flash('Admin user deactivated successfully.', 'success')
        else:
             flash('User not found or already inactive.', 'info')
             
    except Exception as e:
        print(f"Error deactivating user: {e}")
        flash(f'Error deactivating user: {e}', 'error')
    finally:
        if conn and conn.is_connected():
            conn.close()
    
    return redirect(url_for('user_management'))

## 5.2. Dashboard & Inventory Routes

@app.route('/admin')
@app.route('/admin/dashboard')
@login_required 
def admin_dashboard():
    """Renders the administrative management panel/dashboard."""
    
    stations = get_stations_for_dropdowns()
    schedules = get_all_schedules() 
    
    # Fetch simple stats for the main dashboard view
    total_bookings = 0
    total_revenue = 0.0
    trains = []
    
    conn = get_db_connection()
    if conn:
        try:
            cursor = conn.cursor(dictionary=True)
            
            # Fetch Trains
            cursor.execute("SELECT train_id, train_number, train_name FROM Trains")
            trains = cursor.fetchall()
            
            # Fetch Stats
            cursor.execute("SELECT COUNT(booking_detail_id) AS total_bookings FROM Bookings")
            total_bookings = cursor.fetchone().get('total_bookings', 0)

            cursor.execute("SELECT SUM(total_price) AS total_revenue FROM Transactions")
            revenue_result = cursor.fetchone().get('total_revenue')
            total_revenue = float(revenue_result) if revenue_result else 0.0

        except mysql.connector.Error as err:
            print(f"Error fetching dashboard stats: {err}")
            flash(f"Error fetching dashboard data: {err}", 'error')
        finally:
            if conn and conn.is_connected():
                conn.close()

    return render_template('admin_dashboard.html', 
        stations=stations, 
        trains=trains, 
        schedules=schedules,
        total_bookings=total_bookings,
        total_revenue=total_revenue
    )

@app.route('/admin/add_train', methods=['POST'])
@login_required 
def add_new_train():
    """Handles the form submission for adding a new train."""
    train_number = request.form.get('train_number')
    train_name = request.form.get('train_name')
    try:
        capacity = int(request.form.get('capacity'))
    except ValueError:
        flash("Capacity must be a valid number.", 'error')
        return redirect(url_for('admin_dashboard'))

    success, message = add_train_to_db(train_number, train_name, capacity)
    
    if success:
        flash(f"Train **{train_name}** added successfully.", 'success')
    else:
        flash(f"Failed to add train. Reason: {message}", 'error')

    return redirect(url_for('admin_dashboard'))


@app.route('/admin/add_schedule', methods=['POST'])
@login_required 
def add_new_schedule():
    """Handles the form submission for adding a new schedule."""
    try:
        train_id = request.form.get('train_id')
        source_id = request.form.get('source_station')
        dest_id = request.form.get('destination_station')
        dep_time = request.form.get('departure_time')
        arr_time = request.form.get('arrival_time')
        base_price = float(request.form.get('base_price'))
    except ValueError:
        flash("Invalid input data for schedule (check price format).", 'error')
        return redirect(url_for('admin_dashboard'))

    if source_id == dest_id:
        flash("Source and Destination stations cannot be the same.", 'error')
        return redirect(url_for('admin_dashboard'))

    success, message = add_schedule_to_db(train_id, source_id, dest_id, dep_time, arr_time, base_price)
    
    if success:
        flash("Schedule added successfully.", 'success')
    else:
        flash(f"Failed to add schedule. Reason: {message}", 'error')

    return redirect(url_for('admin_dashboard'))

@app.route('/admin/delete_schedule/<int:schedule_id>', methods=['POST'])
@login_required 
def delete_schedule(schedule_id):
    """Handles the deletion of a schedule."""
    
    success, message = delete_schedule_from_db(schedule_id)
    
    if success:
        flash(f"Schedule ID **{schedule_id}** deleted successfully.", 'success')
    else:
        flash(f"Failed to delete schedule. Reason: {message}", 'error')

    return redirect(url_for('admin_dashboard'))

@app.route('/admin/bookings')
@login_required 
def view_all_bookings():
    """Renders a page showing all bookings and their details."""
    try:
        bookings = get_all_bookings_data()
        return render_template('view_bookings.html', bookings=bookings)
        
    except Exception as e:
        flash(f"Error fetching bookings: {e}", 'error')
        return redirect(url_for('admin_dashboard'))

@app.route('/admin/users')
@login_required 
def user_management():
    """Renders a page for managing user accounts."""
    try:
        users = get_all_users_data()
        return render_template('user_management.html', users=users)
        
    except Exception as e:
        flash(f"Error fetching users: {e}", 'error')
        return redirect(url_for('admin_dashboard'))


@app.route('/admin/revenue')
@login_required 
def revenue_report():
    """Renders a page displaying calculated revenue reports."""
    try:
        report_data = get_revenue_data()
        return render_template('revenue_report.html', 
                               total_revenue=report_data['total_revenue'],
                               top_routes=report_data['top_routes'])
        
    except Exception as e:
        flash(f"Error generating report: {e}", 'error')
        return redirect(url_for('admin_dashboard'))

@app.route('/admin/inventory/stations')
@login_required 
def station_inventory():
    """Renders a page for managing stations and related schedules."""
    try:
        inventory = get_station_and_schedule_inventory()
        return render_template('station_inventory.html', 
                               stations=inventory['stations'], 
                               schedules=inventory['schedules'])
        
    except Exception as e:
        flash(f"Error fetching inventory: {e}", 'error')
        return redirect(url_for('admin_dashboard'))

# ==============================================================================
# 6. MAIN EXECUTION
# ==============================================================================

if __name__ == '__main__':
    print("Starting Flask App...")
    app.run(debug=True)