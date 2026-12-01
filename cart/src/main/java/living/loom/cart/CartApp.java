package living.loom.cart;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.core.type.TypeReference;
import living.loom.contracts.Contracts.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.client.*;
import org.springframework.web.server.ResponseStatusException;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;

@SpringBootApplication
@RestController
public class CartApp {
    record Quantity(Integer quantity) {}
    private static final UUID EMPTY = new UUID(0, 0);
    private final JdbcClient db;
    private final ObjectMapper json;
    private final RestClient catalog;
    private final String serviceKey;

    CartApp(JdbcClient db, ObjectMapper json, @Value("${LOOM_CATALOG_URL:http://127.0.0.1:8081}") String catalogUrl,
            @Value("${LOOM_SERVICE_KEY:local-service-key}") String serviceKey) {
        this.db = db;
        this.json = json;
        this.serviceKey = serviceKey;
        var factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(2000);
        factory.setReadTimeout(4000);
        this.catalog = RestClient.builder().baseUrl(catalogUrl).requestFactory(factory).build();
    }

    public static void main(String[] args) {
        SpringApplication.run(CartApp.class, args);
    }

    @GetMapping("/api/carts/{id}")
    Cart get(@PathVariable UUID id) {
        return db.sql("SELECT revision,items FROM shopping_cart WHERE id=?").param(id)
                .query((rs, row) -> new Cart(rs.getObject(1, UUID.class), decode(rs.getString(2))))
                .optional().orElse(new Cart(EMPTY, Map.of()));
    }

    @PutMapping("/api/carts/{id}/items/{sku}")
    synchronized Cart put(@PathVariable UUID id, @PathVariable String sku, @RequestBody Quantity body) {
        Integer quantity = body.quantity();
        if (quantity == null || quantity < 0 || quantity > 99) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Quantity must be between 0 and 99.");
        }
        var items = new LinkedHashMap<>(get(id).items());
        if (quantity == 0) {
            items.remove(sku);
        } else {
            if (!items.containsKey(sku) && items.size() >= 50) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Cart is limited to 50 products.");
            }
            Product product;
            try {
                product = catalog.get().uri("/api/products/{sku}", sku).retrieve().body(Product.class);
            } catch (HttpClientErrorException.NotFound ex) {
                throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Product not found.");
            } catch (RestClientException ex) {
                throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Catalog temporarily unavailable.");
            }
            if (product == null || quantity > product.stock()) {
                throw new ResponseStatusException(HttpStatus.CONFLICT, "Insufficient stock.");
            }
            items.put(sku, quantity);
        }
        Cart cart = new Cart(UUID.randomUUID(), items);
        db.sql("MERGE INTO shopping_cart KEY(id) VALUES (?, ?, ?)").params(id, cart.revision(), encode(items)).update();
        return cart;
    }

    @DeleteMapping("/internal/carts/{id}/{revision}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    synchronized void clear(@PathVariable UUID id, @PathVariable UUID revision,
                            @RequestHeader(value="X-Service-Key", defaultValue="") String key) {
        if (!MessageDigest.isEqual(key.getBytes(StandardCharsets.UTF_8), serviceKey.getBytes(StandardCharsets.UTF_8))) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Invalid credentials.");
        }
        db.sql("DELETE FROM shopping_cart WHERE id=? AND revision=?").params(id, revision).update();
    }

    private Map<String, Integer> decode(String value) {
        try {
            return json.readValue(value, new TypeReference<>() {});
        } catch (Exception ex) {
            throw new IllegalStateException("Could not read cart", ex);
        }
    }

    private String encode(Map<String, Integer> items) {
        try {
            return json.writeValueAsString(items);
        } catch (Exception ex) {
            throw new IllegalStateException("Could not encode cart", ex);
        }
    }
}
