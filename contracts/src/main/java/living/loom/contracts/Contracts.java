package living.loom.contracts;

import java.util.Map;
import java.util.List;
import java.util.UUID;

public final class Contracts {
    private Contracts() {}

    public record Product(String id, String name, String category, String description,
                          long price, int stock, String image) {}
    public record Cart(UUID revision, Map<String, Integer> items) {}
    public record Line(String id, String name, long price, int quantity) {}
    public record Reservation(Map<String, Integer> items) {}
    public record Invoice(List<Line> lines) {}
}
