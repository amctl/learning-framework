import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.List;
import org.junit.jupiter.api.Test;

public class InorderTest {
    @Test
    void emptyTreeReturnsEmptyList() {
        assertEquals(List.of(), Inorder.traversal(null));
    }

    @Test
    void singleNodeTree() {
        Inorder.TreeNode root = new Inorder.TreeNode(42);
        assertEquals(List.of(42), Inorder.traversal(root));
    }

    @Test
    void asymmetricTreeInorder() {
        Inorder.TreeNode root = new Inorder.TreeNode(
            2,
            new Inorder.TreeNode(1),
            new Inorder.TreeNode(3, null, new Inorder.TreeNode(4))
        );
        assertEquals(List.of(1, 2, 3, 4), Inorder.traversal(root));
    }
}
