class BstInsert {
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

    public static TreeNode insert(TreeNode root, int value) {
        // Bug: fails to attach new child when root is non-null
        if (root == null) {
            return new TreeNode(value);
        }
        return root;
    }
}
