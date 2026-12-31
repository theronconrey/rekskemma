-- 002: accounts with passwords, administrators, and a log of administrative acts.
ALTER TABLE movements DROP CONSTRAINT movements_kind_check;
ALTER TABLE movements ADD CONSTRAINT movements_kind_check CHECK (kind IN (
                         'bin_created', 'bin_moved', 'bin_retired', 'bin_restored',
                         'bin_assigned', 'stock',
                         'location_created', 'location_moved', 'location_renamed',
                         'location_retired', 'location_restored', 'location_setting',
                         'cart_opened', 'cart_staged', 'cart_claimed', 'cart_used', 'cart_closed',
                         'asset_received', 'asset_to_bin', 'asset_to_cart', 'asset_installed',
                         'asset_sent_out', 'asset_returned', 'asset_sanitized',
                         'asset_condition', 'asset_owner', 'asset_vendor', 'asset_disposed',
                         'host_base_set', 'base_model_created', 'model_accepted', 'model_rejected',
                         'step_proposed', 'step_confirmed', 'step_rejected', 'review_followed',
                         'replacement_requested', 'replacement_closed',
                         'review_opened', 'review_recommended', 'review_accepted',
                         'review_rejected', 'review_restored',
                         'work_order_opened', 'work_order_linked', 'work_order_state',
                         'work_order_closed', 'stock_reserved', 'stock_released', 'stock_borrowed',
                         'asset_reserved', 'asset_released', 'asset_borrowed',
                         'account_created', 'account_changed', 'setting_changed'));

-- ---------------------------------------------------------------------------
-- Accounts: who may sign in, and who administers
-- ---------------------------------------------------------------------------

-- A local account. The name is what the log records against every change, so it
-- is never reused for someone else: an account is switched off, not deleted.
-- The password is stored only as a salted hash made by the app.
--   is_admin       may add accounts, switch them off, and change settings. The
--                  account made at setup holds this until it is given to others
--   session_epoch  raised whenever the password changes or the account is
--                  switched off, which signs out every browser still signed in
CREATE TABLE accounts (
    name          text PRIMARY KEY CHECK (name = lower(btrim(name)) AND name <> ''),
    password_hash text NOT NULL,
    is_admin      boolean NOT NULL DEFAULT false,
    active        boolean NOT NULL DEFAULT true,
    session_epoch integer NOT NULL DEFAULT 0,
    created_at    timestamptz NOT NULL DEFAULT now(),
    created_by    text NOT NULL,
    last_login_at timestamptz,
    failed_logins integer NOT NULL DEFAULT 0,
    locked_until  timestamptz
);
CREATE TRIGGER no_delete BEFORE DELETE ON accounts
    FOR EACH ROW EXECUTE FUNCTION forbid_change();

CREATE FUNCTION is_admin(p_name text) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT coalesce((SELECT is_admin AND active FROM accounts WHERE name = lower(btrim(p_name))), false)
$$;

CREATE FUNCTION must_be_admin() RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT is_admin(current_actor()) THEN
        RAISE EXCEPTION 'only an administrator can do that';
    END IF;
END $$;

-- Add an account. The very first one is made at setup, by whoever installs, and
-- is an administrator. After that only an administrator can add one.
CREATE FUNCTION create_account(p_name text, p_password_hash text, p_admin boolean DEFAULT false) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_name text := lower(btrim(p_name));
    first  boolean := NOT EXISTS (SELECT 1 FROM accounts);
BEGIN
    IF NOT first THEN
        PERFORM must_be_admin();
    END IF;
    IF v_name = '' OR v_name IS NULL THEN
        RAISE EXCEPTION 'give the account a name';
    END IF;
    IF nullif(p_password_hash, '') IS NULL THEN
        RAISE EXCEPTION 'give the account a password';
    END IF;
    IF EXISTS (SELECT 1 FROM accounts WHERE name = v_name) THEN
        RAISE EXCEPTION 'there is already an account called %', v_name;
    END IF;
    INSERT INTO accounts (name, password_hash, is_admin, created_by)
    VALUES (v_name, p_password_hash, first OR p_admin, CASE WHEN first THEN v_name ELSE current_actor() END);
    INSERT INTO movements (actor, kind, note)
    VALUES (CASE WHEN first THEN v_name ELSE current_actor() END, 'account_created',
            v_name || CASE WHEN first THEN ', the first account, at setup' WHEN p_admin THEN ', an administrator' ELSE '' END);
END $$;

-- Switch an account on or off, or give or take away administration. There is
-- always at least one administrator who can sign in.
CREATE FUNCTION set_account(p_name text, p_active boolean DEFAULT NULL, p_admin boolean DEFAULT NULL) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a accounts%ROWTYPE;
BEGIN
    PERFORM must_be_admin();
    SELECT * INTO a FROM accounts WHERE name = lower(btrim(p_name)) FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'there is no account called %', p_name;
    END IF;
    IF a.is_admin AND a.active AND (p_active IS FALSE OR p_admin IS FALSE)
       AND NOT EXISTS (SELECT 1 FROM accounts WHERE is_admin AND active AND name <> a.name) THEN
        RAISE EXCEPTION '% is the only administrator; make someone else one first', a.name;
    END IF;
    UPDATE accounts SET active = coalesce(p_active, active), is_admin = coalesce(p_admin, is_admin),
           session_epoch = session_epoch + CASE WHEN p_active IS FALSE THEN 1 ELSE 0 END,
           failed_logins = 0, locked_until = NULL
    WHERE name = a.name;
    INSERT INTO movements (actor, kind, note)
    VALUES (current_actor(), 'account_changed', a.name || ': '
            || concat_ws(', ',
                 CASE WHEN p_active IS NOT NULL AND p_active <> a.active THEN CASE WHEN p_active THEN 'switched on' ELSE 'switched off' END END,
                 CASE WHEN p_admin IS NOT NULL AND p_admin <> a.is_admin THEN CASE WHEN p_admin THEN 'made an administrator' ELSE 'no longer an administrator' END END,
                 CASE WHEN coalesce(p_active, a.active) = a.active AND coalesce(p_admin, a.is_admin) = a.is_admin THEN 'no change' END));
END $$;

-- Change a password: your own, or anyone's if you administer. Every browser
-- signed in to that account is signed out.
CREATE FUNCTION set_account_password(p_name text, p_password_hash text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_name text := lower(btrim(p_name));
BEGIN
    IF v_name <> lower(btrim(current_actor())) THEN
        PERFORM must_be_admin();
    END IF;
    IF nullif(p_password_hash, '') IS NULL THEN
        RAISE EXCEPTION 'give the new password';
    END IF;
    UPDATE accounts SET password_hash = p_password_hash, session_epoch = session_epoch + 1,
           failed_logins = 0, locked_until = NULL
    WHERE name = v_name;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'there is no account called %', p_name;
    END IF;
    INSERT INTO movements (actor, kind, note)
    VALUES (current_actor(), 'account_changed',
            v_name || ': password changed' || CASE WHEN v_name <> lower(btrim(current_actor())) THEN ' by an administrator' ELSE '' END);
END $$;

-- Record a sign-in attempt. Five wrong passwords in a row lock the account for
-- five minutes, which makes guessing slow without locking anyone out for long.
CREATE FUNCTION record_sign_in(p_name text, p_ok boolean) RETURNS void
LANGUAGE sql AS $$
    UPDATE accounts SET
        last_login_at = CASE WHEN p_ok THEN now() ELSE last_login_at END,
        failed_logins = CASE WHEN p_ok THEN 0 ELSE failed_logins + 1 END,
        locked_until  = CASE WHEN p_ok THEN NULL
                             WHEN failed_logins + 1 >= 5 THEN now() + interval '5 minutes'
                             ELSE locked_until END
    WHERE name = lower(btrim(p_name))
$$;

-- Change a setting. Administrators only, and it goes on the log.
CREATE FUNCTION set_setting(p_key text, p_value text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    was text;
BEGIN
    PERFORM must_be_admin();
    SELECT value INTO was FROM settings WHERE key = p_key FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'there is no setting called %', p_key;
    END IF;
    IF was = p_value THEN
        RETURN;     -- nothing changed, so nothing for the log
    END IF;
    UPDATE settings SET value = p_value WHERE key = p_key;
    INSERT INTO movements (actor, kind, note)
    VALUES (current_actor(), 'setting_changed', p_key || ': ' || was || ' -> ' || p_value);
END $$;

INSERT INTO schema_version (version, name) VALUES (2, 'accounts');
