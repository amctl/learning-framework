import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

class BstSearchTest {
    @Test
    void emptyTreeReturnsFalse() {
        assertFalse(BstSearch.contains(null, 5));
    }

    @Test
    void findsValuesInLeftAndRightSubtrees() {
        BstSearch.TreeNode root = new BstSearch.TreeNode(
            5,
            new BstSearch.TreeNode(2, new BstSearch.TreeNode(1), new BstSearch.TreeNode(3)),
            new BstSearch.TreeNode(8, new BstSearch.TreeNode(6), null)
        );
        assertTrue(BstSearch.contains(root, 5));
        assertTrue(BstSearch.contains(root, 3));
        assertTrue(BstSearch.contains(root, 6));
        assertFalse(BstSearch.contains(root, 7));
    }
}
