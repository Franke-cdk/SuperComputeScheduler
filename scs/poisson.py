"""Fixed one-dimensional Poisson kernel. No imports from the task directory."""
import json
import sys


def solve(length, source, points):
    # Thomas algorithm for -u'' = source with homogeneous Dirichlet endpoints.
    h = length / (points - 1)
    count = points - 2
    diagonal, right = [2.0] * count, [source * h * h] * count
    for i in range(1, count):
        factor = -1 / diagonal[i-1]
        diagonal[i] += factor
        right[i] -= factor * right[i-1]
    values = [0.0] * count
    values[-1] = right[-1] / diagonal[-1]
    for i in range(count - 2, -1, -1):
        values[i] = (right[i] + values[i+1]) / diagonal[i]
    return [0.0] + values + [0.0]


if __name__ == "__main__":
    # The parent sends normalized numbers only after installing process limits.
    values = solve(**json.loads(sys.stdin.buffer.read(4096)))
    with open("values.json", "x", encoding="ascii") as stream:
        json.dump(values, stream, allow_nan=False)
