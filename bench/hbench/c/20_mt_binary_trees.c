#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define MIN_DEPTH 4
#define MAX_DEPTH 16
#define ROUNDS    2
#define THREADS   16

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

typedef struct {
    int64_t sum;
} WorkerArgs;

static void *worker(void *arg) {
    WorkerArgs *w = (WorkerArgs *)arg;
    int64_t sum = 0;
    for (int r = 0; r < ROUNDS; r++) {
        for (int depth = MIN_DEPTH; depth <= MAX_DEPTH; depth += 2) {
            int iters = (1 << (MAX_DEPTH - depth + MIN_DEPTH)) / THREADS;
            for (int i = 0; i < iters; i++) {
                Node *t = make_tree(depth);
                sum += check_tree(t);
                free_tree(t);
            }
        }
    }
    w->sum = sum;
    return NULL;
}

int main(void) {
    const int stretch_depth = MAX_DEPTH + 1;
    Node *stretch = make_tree(stretch_depth);
    int64_t stretch_check = check_tree(stretch);
    free_tree(stretch);

    Node *long_lived = make_tree(MAX_DEPTH);

    pthread_t th[THREADS];
    WorkerArgs args[THREADS];
    for (int t = 0; t < THREADS; t++) {
        args[t].sum = 0;
        if (pthread_create(&th[t], NULL, worker, &args[t]) != 0) abort();
    }

    int64_t total_check = 0;
    for (int t = 0; t < THREADS; t++) {
        pthread_join(th[t], NULL);
        total_check += args[t].sum;
    }

    int64_t long_check = check_tree(long_lived);
    free_tree(long_lived);

    printf("RESULT=%lld:%lld:%lld\n",
           (long long)stretch_check,
           (long long)total_check,
           (long long)long_check);
    return 0;
}
