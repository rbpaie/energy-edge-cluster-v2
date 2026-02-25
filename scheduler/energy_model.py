import pickle
import numpy as np
from sklearn.linear_model import LinearRegression

class EnergyModel:
    def __init__(self):
        self.model = LinearRegression()
        self._trained = False

    def train(self, X, y):
        self.model.fit(X, y)
        self._trained = True
        with open("energy_model.pkl", "wb") as f:
            pickle.dump(self.model, f)

    def load(self):
        try:
            with open("energy_model.pkl", "rb") as f:
                self.model = pickle.load(f)
                self._trained = True
                print("Loaded energy model from energy_model.pkl")
        except FileNotFoundError:
            print("No energy_model.pkl found — starting with default untrained model")
            # Seed with synthetic data so predictions work immediately
            X_seed = np.array([[0.2, 45, 0, 1500, 3],
                                [0.5, 55, 2, 1800, 5],
                                [0.8, 65, 5, 2000, 7]])
            y_seed = np.array([2.5, 5.0, 8.0])
            self.model.fit(X_seed, y_seed)
            self._trained = True

    def predict(self, X):
        return self.model.predict(X)
