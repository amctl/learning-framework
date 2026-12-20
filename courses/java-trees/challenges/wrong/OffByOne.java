import java.util.ArrayList;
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
        // Bug: preorder (node, left, right) instead of inorder
        List<Integer> out = new ArrayList<>();
        dfs(root, out);
        return out;
    }

    private static void dfs(TreeNode node, List<Integer> out) {
        if (node == null) {
            return;
        }
        out.add(node.val);
        dfs(node.left, out);
        dfs(node.right, out);
    }
}
