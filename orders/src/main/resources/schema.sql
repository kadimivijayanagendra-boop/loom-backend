CREATE TABLE IF NOT EXISTS purchase (
  id UUID PRIMARY KEY,
  cart_id UUID NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE NOT NULL,
  customer CLOB NOT NULL,
  items CLOB NOT NULL,
  invoice CLOB,
  failure VARCHAR(400)
);
CREATE INDEX IF NOT EXISTS purchase_cart ON purchase(cart_id);
