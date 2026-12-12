extern "C" __global__ void intent_distance(
    const float *prototypes, const float *features, const float *mask,
    float *output, unsigned int rows, unsigned int columns) {
    const unsigned int row = threadIdx.x;
    if (row >= rows) {
        return;
    }

    float distance = 0.0f;
    for (unsigned int column = 0; column < columns; ++column) {
        const float delta = prototypes[row * columns + column] - features[column];
        distance += delta * delta * mask[column];
    }
    output[row] = distance;
}
