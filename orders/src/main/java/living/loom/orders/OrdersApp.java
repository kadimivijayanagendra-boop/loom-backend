package living.loom.orders;

import com.fasterxml.jackson.databind.ObjectMapper;
import living.loom.contracts.Contracts.*;
import jakarta.validation.Valid;
import jakarta.validation.constraints.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.client.*;
import org.springframework.web.server.ResponseStatusException;

import java.time.OffsetDateTime;
import java.util.*;

@SpringBootApplication
@RestController
@RequestMapping("/api/orders")
public class OrdersApp {
    record Customer(@NotBlank @Size(max=100) String name,
                    @NotBlank @Email @Size(max=160) String email,
                    @NotBlank @Size(max=250) String address) {}
    record Checkout(@NotNull UUID revision, @NotNull @Valid Customer customer) {}
    record Purchase(UUID id, UUID cartId, OffsetDateTime createdAt, String customer,
                    String items, String invoice, String failure) {}
    record Order(UUID id, OffsetDateTime createdAt, Customer customer, List<Line> lines,
                 long total, String status, String payment) {}

    private final JdbcClient db;
    private final ObjectMapper json;
    private final RestClient carts;
    private final RestClient catalog;
    private final String serviceKey;

    OrdersApp(JdbcClient db, ObjectMapper json,
              @Value("${LOOM_CART_URL:http://127.0.0.1:8082}") String cartUrl,
              @Value("${LOOM_CATALOG_URL:http://127.0.0.1:8081}") String catalogUrl,
              @Value("${LOOM_SERVICE_KEY:local-service-key}") String serviceKey) {
        this.db = db;
        this.json = json;
        this.carts = client(cartUrl);
        this.catalog = client(catalogUrl);
        this.serviceKey = serviceKey;
    }

    private RestClient client(String url) {
        var factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(2000);
        factory.setReadTimeout(4000);
        return RestClient.builder().baseUrl(url).requestFactory(factory).build();
    }

    public static void main(String[] args) {
        SpringApplication.run(OrdersApp.class, args);
    }

    @GetMapping("/{cartId}")
    List<Order> history(@PathVariable UUID cartId) {
        return db.sql("SELECT * FROM purchase WHERE cart_id=? AND invoice IS NOT NULL ORDER BY created_at DESC")
                .param(cartId).query(Purchase.class).list().stream()
                .map(record -> order(record, decode(record.invoice(), Invoice.class))).toList();
    }

    @PostMapping("/{cartId}")
    synchronized Order checkout(@PathVariable UUID cartId, @RequestBody @Valid Checkout request) {
        UUID id = request.revision();
        Purchase purchase = db.sql("SELECT * FROM purchase WHERE id=?").param(id)
                .query(Purchase.class).optional().orElseGet(() -> begin(cartId, request));
        if (!purchase.cartId().equals(cartId)) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Order not found.");
        }
        if (purchase.failure() != null) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, purchase.failure());
        }
        Invoice invoice = purchase.invoice() == null ? confirm(purchase) : decode(purchase.invoice(), Invoice.class);
        try {
            carts.delete().uri("/internal/carts/{id}/{revision}", cartId, id)
                    .header("X-Service-Key", serviceKey).retrieve().toBodilessEntity();
        } catch (RestClientException ex) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE,
                    "Your order is saved. Retry to finish checkout.");
        }
        return order(purchase, invoice);
    }

    private Purchase begin(UUID cartId, Checkout request) {
        Cart cart;
        try {
            cart = carts.get().uri("/api/carts/{id}", cartId).retrieve().body(Cart.class);
        } catch (RestClientException ex) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Cart temporarily unavailable.");
        }
        if (cart == null || !request.revision().equals(cart.revision()) || cart.items().isEmpty()) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "Cart changed or empty. Refresh and try again.");
        }
        var purchase = new Purchase(cart.revision(), cartId, OffsetDateTime.now(), encode(request.customer()),
                encode(new Reservation(cart.items())), null, null);
        db.sql("INSERT INTO purchase (id, cart_id, created_at, customer, items) VALUES (?, ?, ?, ?, ?)")
                .params(purchase.id(), cartId, purchase.createdAt(), purchase.customer(), purchase.items()).update();
        return purchase;
    }

    private Invoice confirm(Purchase purchase) {
        Invoice invoice;
        try {
            invoice = catalog.post().uri("/internal/reservations/{id}", purchase.id())
                    .header("X-Service-Key", serviceKey).body(decode(purchase.items(), Reservation.class))
                    .retrieve().body(Invoice.class);
        } catch (HttpClientErrorException.Conflict | HttpClientErrorException.NotFound ex) {
            String reason = "Stock changed. Update your bag and try again.";
            db.sql("UPDATE purchase SET failure=? WHERE id=?").params(reason, purchase.id()).update();
            throw new ResponseStatusException(HttpStatus.CONFLICT, reason);
        } catch (RestClientException ex) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Checkout temporarily unavailable. Retry this checkout.");
        }
        if (invoice == null) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Checkout temporarily unavailable. Retry this checkout.");
        }
        db.sql("UPDATE purchase SET invoice=? WHERE id=?").params(encode(invoice), purchase.id()).update();
        return invoice;
    }

    private Order order(Purchase purchase, Invoice invoice) {
        long total = invoice.lines().stream().mapToLong(line -> line.price() * line.quantity()).sum();
        return new Order(purchase.id(), purchase.createdAt(), decode(purchase.customer(), Customer.class),
                invoice.lines(), total, "Confirmed", "Cash on delivery");
    }

    private String encode(Object value) {
        try {
            return json.writeValueAsString(value);
        } catch (Exception ex) {
            throw new IllegalStateException("Could not encode order", ex);
        }
    }

    private <T> T decode(String value, Class<T> type) {
        try {
            return json.readValue(value, type);
        } catch (Exception ex) {
            throw new IllegalStateException("Could not read order", ex);
        }
    }
}
