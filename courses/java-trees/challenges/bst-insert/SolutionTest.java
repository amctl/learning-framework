import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

import org.junit.jupiter.api.Test;

class BstInsertTest {
    @Test
    void insertsIntoEmptyTree() {
        BstInsert.TreeNode root = BstInsert.insert(null, 10);
        assertNotNull(root);
        assertEquals(10, root.val);
    }

    @Test
    void insertsSmallerLeftAndLargerRightAndIgnoresDuplicate() {
        BstInsert.TreeNode root = BstInsert.insert(null, 5);
        root = BstInsert.insert(root, 2);
        root = BstInsert.insert(root, 8);
        root = BstInsert.insert(root, 5);

        assertEquals(5, root.val);
        assertNotNull(root.left);
        assertEquals(2, root.left.val);
        assertNotNull(root.right);
        assertEquals(8, root.right.val);
        assertNull(root.left.left);
        assertNull(root.left.right);
    }
}
