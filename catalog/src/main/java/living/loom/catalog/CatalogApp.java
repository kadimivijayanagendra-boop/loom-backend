package living.loom.catalog;

import com.fasterxml.jackson.databind.ObjectMapper;
import living.loom.contracts.Contracts.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.*;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;

@SpringBootApplication
@RestController
public class CatalogApp implements ApplicationRunner {
    private static final Set<String> CATEGORIES = Set.of("Living room", "Lighting", "Décor", "Textiles");
    private final JdbcClient db;
    private final TransactionTemplate transaction;
    private final ObjectMapper json;
    private final String writeKey;
    private final String serviceKey;

    CatalogApp(JdbcClient db, TransactionTemplate transaction, ObjectMapper json,
               @Value("${LOOM_WRITE_KEY:local-upload-key}") String writeKey,
               @Value("${LOOM_SERVICE_KEY:local-service-key}") String serviceKey) {
        this.db = db;
        this.transaction = transaction;
        this.json = json;
        this.writeKey = writeKey;
        this.serviceKey = serviceKey;
    }

    public static void main(String[] args) {
        SpringApplication.run(CatalogApp.class, args);
    }

    @Override
    public void run(ApplicationArguments args) throws Exception {
        String content = new ClassPathResource("products.csv").getContentAsString(StandardCharsets.UTF_8);
        transaction.executeWithoutResult(status -> {
            if (db.sql("SELECT id FROM catalog_init WHERE id=1").query(Integer.class).optional().isPresent()) return;
            content.lines().filter(line -> !line.isBlank()).forEach(line -> {
                String[] field = line.split("\\|");
                insert(new Product(field[0], field[1], field[2], field[3],
                        Long.parseLong(field[4]), Integer.parseInt(field[5]), field[6]));
            });
            db.sql("INSERT INTO catalog_init VALUES (1)").update();
        });
    }

    @GetMapping("/api/products")
    List<Product> products() {
        return db.sql("SELECT * FROM product ORDER BY CASE id WHEN 'haven-sofa' THEN 0 WHEN 'forma-chair' THEN 1 WHEN 'grove-table' THEN 2 WHEN 'halo-lamp' THEN 3 WHEN 'kinfolk-vase' THEN 4 WHEN 'linen-cushion' THEN 5 ELSE 6 END, name")
                .query(Product.class).list();
    }

    @GetMapping("/api/products/{id}")
    Product product(@PathVariable String id) {
        return db.sql("SELECT * FROM product WHERE id=?").param(id).query(Product.class).optional()
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Product not found."));
    }

    @PostMapping("/api/products")
    @ResponseStatus(HttpStatus.CREATED)
    synchronized Product publish(@RequestHeader(value="X-Write-Key", defaultValue="") String key, @RequestBody Product product) {
        authorize(key, writeKey);
        validate(product);
        try {
            insert(product);
        } catch (org.springframework.dao.DuplicateKeyException ex) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "This SKU already exists.");
        }
        return product;
    }

    record ImportResult(int created, int updated) {}

    @PostMapping("/api/products/import")
    synchronized ImportResult importProducts(@RequestHeader(value="X-Write-Key", defaultValue="") String key,
                                             @RequestBody List<Product> products) {
        authorize(key, writeKey);
        if (products.isEmpty() || products.size() > 500) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Import requires 1 to 500 products.");
        }
        return transaction.execute(status -> {
            int created = 0;
            Set<String> seen = new HashSet<>();
            for (Product row : products) {
                if (row == null || row.id() == null || !seen.add(row.id())) {
                    throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Missing or duplicate SKU.");
                }
                var previous = db.sql("SELECT image FROM product WHERE id=?").param(row.id())
                        .query(String.class).optional();
                String image = row.image() == null || row.image().isBlank()
                        ? previous.orElse("/images/placeholder.svg") : row.image();
                Product product = new Product(row.id(), row.name(), row.category(), row.description(),
                        row.price(), row.stock(), image);
                validate(product);
                if (previous.isEmpty()) {
                    insert(product);
                    created++;
                } else {
                    db.sql("UPDATE product SET name=?,category=?,description=?,price=?,stock=?,image=? WHERE id=?")
                            .params(product.name(), product.category(), product.description(), product.price(),
                                    product.stock(), product.image(), product.id()).update();
                }
            }
            return new ImportResult(created, products.size() - created);
        });
    }

    @PostMapping("/internal/reservations/{id}")
    synchronized Invoice reserve(@RequestHeader(value="X-Service-Key", defaultValue="") String key,
                                 @PathVariable UUID id, @RequestBody Reservation reservation) {
        authorize(key, serviceKey);
        var items = reservation.items();
        if (items == null || items.isEmpty() || items.size() > 50 ||
                items.values().stream().anyMatch(quantity -> quantity == null || quantity < 1 || quantity > 99)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid reservation.");
        }
        String request = encode(new TreeMap<>(items));
        return transaction.execute(status -> {
            var prior = db.sql("SELECT request_json, invoice_json FROM reservation WHERE id=?").param(id)
                    .query((rs, row) -> List.of(rs.getString(1), rs.getString(2))).optional();
            if (prior.isPresent()) {
                if (!request.equals(prior.get().getFirst())) {
                    throw new ResponseStatusException(HttpStatus.CONFLICT, "Reservation details changed.");
                }
                try {
                    return json.readValue(prior.get().getLast(), Invoice.class);
                } catch (Exception ex) {
                    throw new IllegalStateException("Could not read stored invoice", ex);
                }
            }
            List<Line> lines = new ArrayList<>();
            for (var item : new TreeMap<>(items).entrySet()) {
                Product product = product(item.getKey());
                int quantity = item.getValue();
                int updated = db.sql("UPDATE product SET stock=stock-? WHERE id=? AND stock>=?")
                        .params(quantity, product.id(), quantity).update();
                if (updated == 0) {
                    throw new ResponseStatusException(HttpStatus.CONFLICT, product.name() + " has insufficient stock.");
                }
                lines.add(new Line(product.id(), product.name(), product.price(), quantity));
            }
            Invoice invoice = new Invoice(lines);
            db.sql("INSERT INTO reservation VALUES (?, ?, ?)").params(id, request, encode(invoice)).update();
            return invoice;
        });
    }

    private void insert(Product p) {
        db.sql("INSERT INTO product VALUES (?, ?, ?, ?, ?, ?, ?)")
                .params(p.id(), p.name(), p.category(), p.description(), p.price(), p.stock(), p.image()).update();
    }

    private void validate(Product p) {
        if (p.id() == null || !p.id().matches("[a-z0-9][a-z0-9-]{0,79}") ||
                p.name() == null || p.name().isBlank() || p.name().length() > 100 ||
                p.category() == null || !CATEGORIES.contains(p.category()) ||
                p.description() == null || p.description().isBlank() || p.description().length() > 500 ||
                p.price() < 1 || p.price() > 9999999 || p.stock() < 0 || p.stock() > 100000 ||
                p.image() == null || p.image().length() > 1000 ||
                !p.image().matches("https?://[^\\s<>]+|/(images|media)/[a-zA-Z0-9_.-]+")) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Check SKU, category, price, stock and image URL.");
        }
    }

    private static void authorize(String given, String expected) {
        if (!MessageDigest.isEqual(given.getBytes(StandardCharsets.UTF_8), expected.getBytes(StandardCharsets.UTF_8))) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Invalid credentials.");
        }
    }

    private String encode(Object object) {
        try {
            return json.writeValueAsString(object);
        } catch (Exception ex) {
            throw new IllegalStateException("Could not encode reservation", ex);
        }
    }
}
