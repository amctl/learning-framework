import java.util.List;

public class Inorder {
    public static class TreeNode {
        public final int val;
        public TreeNode left;
        public TreeNode right;

        public TreeNode(int val) {
            this(val, null, null);
        }

        public TreeNode(int val, TreeNode left, TreeNode right) {
            this.val = val;
            this.left = left;
            this.right = right;
        }
    }

    public static List<Integer> traversal(TreeNode root) {
        // TODO: implement inorder traversal (left, node, right)
        return List.of();
    }
}
