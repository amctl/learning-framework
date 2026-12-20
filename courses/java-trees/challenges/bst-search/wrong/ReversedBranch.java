class BstSearch {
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

    public static boolean contains(TreeNode root, int target) {
        // Bug: reversed comparison directions
        TreeNode curr = root;
        while (curr != null) {
            if (target == curr.val) {
                return true;
            }
            curr = target > curr.val ? curr.left : curr.right;
        }
        return false;
    }
}
