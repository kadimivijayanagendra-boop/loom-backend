CREATE TABLE IF NOT EXISTS shopping_cart (
  id UUID PRIMARY KEY,
  revision UUID NOT NULL,
  items CLOB NOT NULL
);
