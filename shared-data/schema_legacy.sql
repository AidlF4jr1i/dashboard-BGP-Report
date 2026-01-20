-- Hapus tabel lama jika ada (untuk fresh start)
DROP TABLE IF EXISTS email_logs;
DROP TABLE IF EXISTS peering_candidates;
DROP TABLE IF EXISTS monitoring_state;

-- 1. TABEL STATE MONITORING (Jantung Logika SLA)
CREATE TABLE monitoring_state (
    asn BIGINT PRIMARY KEY,
    current_state VARCHAR(10) NOT NULL DEFAULT 'up', -- 'up' atau 'down'

    -- Pencatat Waktu Detil untuk SLA Logic
    down_event_start TIMESTAMP,       -- Kapan pertama kali terdeteksi down
    last_checked TIMESTAMP,           -- Kapan terakhir script jalan

    -- Fase Eskalasi Incident
    alert_phase INT DEFAULT 0,        
    -- 0: Normal/Baru Down
    -- 1: Email 1 Sent (Cooldown 24h)
    -- 2: Email 2 Sent (Cooldown 7d)
    -- 3: Email 3 Sent (Cooldown 14d)
    -- 4: Shutdown Candidate

    last_email_sent TIMESTAMP,        -- Kapan email terakhir dikirim (acuan cooldown)
    reply_received BOOLEAN DEFAULT FALSE -- Jika TRUE, stop semua alert
);

-- 2. TABEL PEERING CANDIDATES (Untuk Menu Hunter)
CREATE TABLE peering_candidates (
    id SERIAL PRIMARY KEY,
    asn BIGINT NOT NULL,
    name VARCHAR(255),
    ixp VARCHAR(255),
    ip_remote VARCHAR(50),
    ver VARCHAR(10),                  -- 'IPv4' atau 'IPv6'
    my_ip_interface VARCHAR(50),

    scan_date TIMESTAMP DEFAULT NOW(), -- Untuk notifikasi 'Refresh 1 Bulan'
    status VARCHAR(20) DEFAULT 'new'   -- 'new', 'ignored', 'contacted'
);

-- 3. TABEL LOG EMAIL (Hanya Failure)
CREATE TABLE email_logs (
    id SERIAL PRIMARY KEY,
    timestamp TIMESTAMP DEFAULT NOW(),
    asn BIGINT,
    recipient VARCHAR(255),
    subject VARCHAR(255),
    status VARCHAR(20),               -- Fokus simpan yang 'FAILED'
    error_message TEXT
);

-- Indexing biar Dashboard cepat saat load data
CREATE INDEX idx_state_asn ON monitoring_state(asn);
CREATE INDEX idx_candidate_date ON peering_candidates(scan_date);
