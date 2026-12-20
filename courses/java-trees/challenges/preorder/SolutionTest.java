import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.List;
import org.junit.jupiter.api.Test;

class PreorderTest {
    @Test
    void emptyTreeReturnsEmptyList() {
        assertEquals(List.of(), Preorder.traversal(null));
    }

    @Test
    void singleNodeTree() {
        Preorder.TreeNode root = new Preorder.TreeNode(42);
        assertEquals(List.of(42), Preorder.traversal(root));
    }

    @Test
    void asymmetricTreePreorder() {
        Preorder.TreeNode root = new Preorder.TreeNode(
            2,
            new Preorder.TreeNode(1),
            new Preorder.TreeNode(3, null, new Preorder.TreeNode(4))
        );
        assertEquals(List.of(2, 1, 3, 4), Preorder.traversal(root));
    }
}
