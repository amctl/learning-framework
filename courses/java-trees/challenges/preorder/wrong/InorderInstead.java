import java.util.ArrayList;
import java.util.List;

class Preorder {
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
        // Bug: inorder (left, node, right) instead of preorder
        List<Integer> out = new ArrayList<>();
        dfs(root, out);
        return out;
    }

    private static void dfs(TreeNode node, List<Integer> out) {
        if (node == null) {
            return;
        }
        dfs(node.left, out);
        out.add(node.val);
        dfs(node.right, out);
    }
}
