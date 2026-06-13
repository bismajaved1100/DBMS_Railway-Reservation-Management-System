-- Drop the database if it exists to ensure a clean start
DROP DATABASE IF EXISTS railway_db;
CREATE DATABASE railway_db;
USE railway_db;

-- -----------------------------------------------------------
-- 1. Core Tables
-- -----------------------------------------------------------

CREATE TABLE Trains (
    train_id INT AUTO_INCREMENT PRIMARY KEY,
    train_number VARCHAR(10) UNIQUE NOT NULL,
    train_name VARCHAR(100) NOT NULL,
    capacity INT NOT NULL
);

CREATE TABLE Stations (
    station_id INT AUTO_INCREMENT PRIMARY KEY,
    station_name VARCHAR(100) UNIQUE NOT NULL,
    city VARCHAR(100)
);

-- -----------------------------------------------------------
-- 2. Scheduling and Pricing
-- -----------------------------------------------------------

CREATE TABLE Schedules (
    schedule_id INT AUTO_INCREMENT PRIMARY KEY,
    train_id INT,
    source_station_id INT,
    destination_station_id INT,
    departure_time TIME NOT NULL,
    arrival_time TIME NOT NULL,
    base_price DECIMAL(10, 2) NOT NULL,
    FOREIGN KEY (train_id) REFERENCES Trains(train_id),
    FOREIGN KEY (source_station_id) REFERENCES Stations(station_id),
    FOREIGN KEY (destination_station_id) REFERENCES Stations(station_id)
);
-- -----------------------------------------------------------
-- 3. Users and Bookings
-- -----------------------------------------------------------

CREATE TABLE Users (
    user_id INT AUTO_INCREMENT PRIMARY KEY,
    first_name VARCHAR(50) NOT NULL,
    last_name VARCHAR(50) NOT NULL,
    email VARCHAR(100) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL, -- Storing hashed password
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. Create the TRANSACTIONS TABLE (Parent Record)
CREATE TABLE Transactions (
    transaction_id INT AUTO_INCREMENT PRIMARY KEY,
    schedule_id INT NOT NULL,
    user_identifier VARCHAR(255) NOT NULL, 
    booking_date DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    total_price DECIMAL(10, 2) NOT NULL,
    booking_status ENUM('CONFIRMED', 'CANCELLED', 'PENDING') DEFAULT 'CONFIRMED',
    FOREIGN KEY (schedule_id) REFERENCES Schedules(schedule_id)
);

-- 3. Create the BOOKINGS TABLE (Child Record for each seat)
CREATE TABLE Bookings (
    booking_detail_id INT AUTO_INCREMENT PRIMARY KEY,
    transaction_id INT NOT NULL, 
    seat_number VARCHAR(10) NOT NULL,
    price_paid DECIMAL(10, 2) NOT NULL,
    passenger_name VARCHAR(255) NOT NULL,
    cnic VARCHAR(20) NOT NULL,
    mobile_number VARCHAR(20) NOT NULL,
    FOREIGN KEY (transaction_id) REFERENCES Transactions(transaction_id) ON DELETE CASCADE,
    -- Ensures a seat can only be booked once per schedule
    UNIQUE KEY unique_seat_per_schedule (seat_number, transaction_id) 
);

-- -----------------------------------------------------------
-- 4. Administration and Security
-- -----------------------------------------------------------

CREATE TABLE Admin_Users (
    admin_id INT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(50) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL, -- Storing hashed password
    user_status ENUM('Active', 'Inactive') NOT NULL DEFAULT 'Active',
    email VARCHAR(255) UNIQUE NOT NULL,
    reset_token VARCHAR(100) NULL,		-- password reset token
    token_expiration DATETIME NULL
);

-- NOTE: station_id will be assigned automatically (1, 2, 3, etc.)
INSERT INTO Stations (station_name, city) VALUES 
('Lahore Junction', 'Lahore'),           -- ID 1
('Gujranwala Cantt', 'Gujranwala'),       -- ID 2
('Faisalabad Junction', 'Faisalabad'),    -- ID 3
('Sahiwal Railway Station', 'Sahiwal'),   -- ID 4
('Multan Cantt', 'Multan'),               -- ID 5
('Hyderabad Junction', 'Hyderabad'),      -- ID 6
('Karachi Cantt', 'Karachi'),             -- ID 7
('Raiwind City', 'Lahore');               -- ID 8

-- Insert some initial Trains
INSERT INTO Trains (train_number, train_name, capacity) VALUES
('42UP', 'Allama Iqbal Express', 500),    -- ID 1
('5DOWN', 'Green Line', 350),             -- ID 2
('115DN', 'Mehran Express', 400);         -- ID 3

-- Schedule 1: Lahore (1) to Karachi (7) - Overnight Express (approx 18 hours)
INSERT INTO Schedules (train_id, source_station_id, destination_station_id, departure_time, arrival_time, base_price) VALUES 
(1, 1, 7, '18:00:00', '12:00:00', 2500.00); -- Dep 6pm, Arr 12pm next day

-- Schedule 2: Karachi (7) to Lahore (1) - Premium Day Service (approx 19 hours)
INSERT INTO Schedules (train_id, source_station_id, destination_station_id, departure_time, arrival_time, base_price) VALUES 
(2, 7, 1, '15:30:00', '10:30:00', 3200.00); -- Dep 3:30pm, Arr 10:30am next day

-- Schedule 3: Multan (5) to Faisalabad (3) - Inter-City link (approx 4.5 hours)
INSERT INTO Schedules (train_id, source_station_id, destination_station_id, departure_time, arrival_time, base_price) VALUES 
(3, 5, 3, '08:30:00', '13:00:00', 1100.00); -- Morning service

-- Schedule 4: Lahore (1) to Multan (5)
INSERT INTO Schedules (train_id, source_station_id, destination_station_id, departure_time, arrival_time, base_price) VALUES 
(2, 1, 5, '06:00:00', '14:00:00', 1500.00); -- Morning Express (Lahore to Multan)