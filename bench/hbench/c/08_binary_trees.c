#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct Node {
    struct Node *left;
    struct Node *right;
} Node;

static Node *make_tree(int depth) {
    Node *n = (Node *)malloc(sizeof(Node));
    if (!n) abort();
    if (depth > 0) {
        n->left = make_tree(depth - 1);
        n->right = make_tree(depth - 1);
    } else {
        n->left = NULL;
        n->right = NULL;
    }
    return n;
}

static int64_t check_tree(const Node *n) {
    if (!n->left) return 1;
    return 1 + check_tree(n->left) + check_tree(n->right);
}

static void free_tree(Node *n) {
    if (!n) return;
    if (n->left) {
        free_tree(n->left);
        free_tree(n->right);
    }
    free(n);
}

int main(void) {
    const int min_depth = 4;
    const int max_depth = 16;
    const int stretch_depth = max_depth + 1;

    Node *stretch = make_tree(stretch_depth);
    int64_t stretch_check = check_tree(stretch);
    free_tree(stretch);

    Node *long_lived = make_tree(max_depth);

    int64_t total_check = 0;
    for (int depth = min_depth; depth <= max_depth; depth += 2) {
        int iterations = 1 << (max_depth - depth + min_depth);
        int64_t check = 0;
        for (int i = 0; i < iterations; i++) {
            Node *t = make_tree(depth);
            check += check_tree(t);
            free_tree(t);
        }
        total_check += check;
    }

    int64_t long_check = check_tree(long_lived);
    free_tree(long_lived);

    printf("RESULT=%lld:%lld:%lld\n",
           (long long)stretch_check,
           (long long)total_check,
           (long long)long_check);
    return 0;
}
