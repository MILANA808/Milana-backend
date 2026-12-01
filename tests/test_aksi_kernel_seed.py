import numpy as np

from aksi_kernel import QuantumBoltzmannMachine


def test_default_seed_is_neutral_and_reproducible() -> None:
    default = QuantumBoltzmannMachine()
    explicit = QuantumBoltzmannMachine(seed=314159265)
    different = QuantumBoltzmannMachine(seed=314159266)

    np.testing.assert_array_equal(default.weights, explicit.weights)
    assert not np.array_equal(default.weights, different.weights)
