-- Supabase PostgreSQL schema extension for MikroTik ISP Manager.
-- Additive only: preserves existing data and tables.
ALTER TABLE public.hotspot_users
  ADD COLUMN IF NOT EXISTS mac_address text,
  ADD COLUMN IF NOT EXISTS mac_binding_mode text NOT NULL DEFAULT 'first_login'
    CHECK (mac_binding_mode IN ('disabled','first_login','admin_managed')),
  ADD COLUMN IF NOT EXISTS mac_bound_at timestamptz;

CREATE INDEX IF NOT EXISTS idx_hotspot_users_org_status ON public.hotspot_users (organization_id, status);
CREATE INDEX IF NOT EXISTS idx_hotspot_users_mac ON public.hotspot_users (organization_id, mac_address) WHERE mac_address IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.pppoe_plans (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  name text NOT NULL,
  price numeric(12,2) NOT NULL DEFAULT 0 CHECK (price >= 0),
  currency text NOT NULL DEFAULT 'EGP',
  billing_days integer NOT NULL DEFAULT 30 CHECK (billing_days > 0),
  download_kbps integer NOT NULL CHECK (download_kbps > 0),
  upload_kbps integer NOT NULL CHECK (upload_kbps > 0),
  data_limit_mb bigint CHECK (data_limit_mb IS NULL OR data_limit_mb > 0),
  enabled boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT pppoe_plans_org_owner_fkey FOREIGN KEY (organization_id, owner_id)
    REFERENCES public.organizations(id, owner_id) ON DELETE CASCADE,
  CONSTRAINT pppoe_plans_org_name_unique UNIQUE (organization_id, name)
);

CREATE TABLE IF NOT EXISTS public.pppoe_accounts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  router_id uuid REFERENCES public.routers(id) ON DELETE SET NULL,
  plan_id uuid REFERENCES public.pppoe_plans(id) ON DELETE SET NULL,
  username text NOT NULL,
  password_ciphertext text,
  customer_name text NOT NULL DEFAULT '',
  phone text NOT NULL DEFAULT '',
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled','expired','suspended')),
  mac_address text,
  expires_at timestamptz,
  notes text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT pppoe_accounts_org_owner_fkey FOREIGN KEY (organization_id, owner_id)
    REFERENCES public.organizations(id, owner_id) ON DELETE CASCADE,
  CONSTRAINT pppoe_accounts_org_username_unique UNIQUE (organization_id, username)
);

CREATE TABLE IF NOT EXISTS public.pppoe_sessions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  account_id uuid NOT NULL REFERENCES public.pppoe_accounts(id) ON DELETE CASCADE,
  router_id uuid REFERENCES public.routers(id) ON DELETE SET NULL,
  router_session_id text,
  ip_address inet,
  mac_address text,
  caller_id text,
  started_at timestamptz NOT NULL DEFAULT now(),
  ended_at timestamptz,
  bytes_in bigint NOT NULL DEFAULT 0 CHECK (bytes_in >= 0),
  bytes_out bigint NOT NULL DEFAULT 0 CHECK (bytes_out >= 0),
  CONSTRAINT pppoe_sessions_org_owner_fkey FOREIGN KEY (organization_id, owner_id)
    REFERENCES public.organizations(id, owner_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS public.payment_ledger (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  invoice_id uuid REFERENCES public.invoices(id) ON DELETE RESTRICT,
  payment_id uuid REFERENCES public.payments(id) ON DELETE RESTRICT,
  entry_type text NOT NULL CHECK (entry_type IN ('charge','payment','refund','reversal','adjustment')),
  amount numeric(12,2) NOT NULL CHECK (amount <> 0),
  currency text NOT NULL DEFAULT 'EGP',
  reference text,
  notes text,
  created_by uuid REFERENCES auth.users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT payment_ledger_org_owner_fkey FOREIGN KEY (organization_id, owner_id)
    REFERENCES public.organizations(id, owner_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS public.router_sync_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  router_id uuid REFERENCES public.routers(id) ON DELETE CASCADE,
  operation text NOT NULL,
  entity_type text NOT NULL,
  entity_id uuid,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
  attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  request_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
  result_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
  error_message text,
  created_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz,
  finished_at timestamptz,
  CONSTRAINT router_sync_jobs_org_owner_fkey FOREIGN KEY (organization_id, owner_id)
    REFERENCES public.organizations(id, owner_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_pppoe_accounts_org_status ON public.pppoe_accounts (organization_id, status);
CREATE INDEX IF NOT EXISTS idx_pppoe_accounts_router ON public.pppoe_accounts (router_id);
CREATE INDEX IF NOT EXISTS idx_pppoe_sessions_account_started ON public.pppoe_sessions (account_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_pppoe_sessions_org_started ON public.pppoe_sessions (organization_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_payment_ledger_org_created ON public.payment_ledger (organization_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_router_sync_jobs_status_created ON public.router_sync_jobs (status, created_at);

ALTER TABLE public.pppoe_plans ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.pppoe_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.pppoe_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.payment_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.router_sync_jobs ENABLE ROW LEVEL SECURITY;

CREATE POLICY pppoe_plans_owner_access ON public.pppoe_plans FOR ALL TO authenticated
  USING (owner_id = (SELECT auth.uid())) WITH CHECK (owner_id = (SELECT auth.uid()));
CREATE POLICY pppoe_accounts_owner_access ON public.pppoe_accounts FOR ALL TO authenticated
  USING (owner_id = (SELECT auth.uid())) WITH CHECK (owner_id = (SELECT auth.uid()));
CREATE POLICY pppoe_sessions_owner_access ON public.pppoe_sessions FOR ALL TO authenticated
  USING (owner_id = (SELECT auth.uid())) WITH CHECK (owner_id = (SELECT auth.uid()));
CREATE POLICY payment_ledger_owner_select ON public.payment_ledger FOR SELECT TO authenticated
  USING (owner_id = (SELECT auth.uid()));
CREATE POLICY payment_ledger_owner_insert ON public.payment_ledger FOR INSERT TO authenticated
  WITH CHECK (owner_id = (SELECT auth.uid()));
CREATE POLICY router_sync_jobs_owner_access ON public.router_sync_jobs FOR ALL TO authenticated
  USING (owner_id = (SELECT auth.uid())) WITH CHECK (owner_id = (SELECT auth.uid()));

GRANT SELECT, INSERT, UPDATE, DELETE ON public.pppoe_plans TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.pppoe_accounts TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.pppoe_sessions TO authenticated;
GRANT SELECT, INSERT ON public.payment_ledger TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.router_sync_jobs TO authenticated;
