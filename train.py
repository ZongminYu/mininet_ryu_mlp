import os
import torch
import torch.nn as nn

B = 64
epochs = 100

input_dim_ = 2
hidden_dim_ = 20
output_dim_ = 1

model_path_ = 'mlp_model.pth'
_MODEL_CACHE = None

class MLP(nn.Module):
    def __init__(self, input_dim, hidden_dim, output_dim):
        super().__init__()
        self.model =  nn.Sequential(
            nn.Linear(input_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, output_dim)
        )
    def forward(self, data):
        return self.model(data)

def train():
    model = MLP(input_dim_, hidden_dim_, output_dim_)
    optimizer = torch.optim.Adam(model.parameters(), lr=0.001)
    criterion = nn.MSELoss()

    for epoch in range(epochs):
        optimizer.zero_grad()

        features = torch.rand(B, 2)  # 每一行是 [delay, bandwidth]
        features[:, 0] *= 100  # delay ∈ [0, 100)
        features[:, 1] = features[:, 1] * 990 + 10  # bandwidth ∈ [10, 1000)
        print(f'Input: {features.shape}\nSample: {features[0]}')
        output = model(features)
        print(f'Output: {output.shape}\nSample value: {output[0].item():.4f}')
        target_ratio = (features[:, 1] / (features[:, 0].abs() + 1e-6)).unsqueeze(1)
        loss = criterion(output, target_ratio)
        loss.backward()
        optimizer.step()
        if epoch % 10 == 0:
            print(f'Epoch {epoch}, Loss: {loss.item()}')

    torch.save(model.state_dict(), model_path_)
    print(f'Model saved to {model_path_}')

def load_model(path):
    model = MLP(input_dim_, hidden_dim_, output_dim_)
    state = torch.load(path, map_location='cpu')
    model.load_state_dict(state)
    return model


def get_model(force_reload=False):
    """Load the trained model once and reuse it."""
    global _MODEL_CACHE
    if force_reload:
        _MODEL_CACHE = None
    if _MODEL_CACHE is None:
        if not os.path.exists(model_path_):
            train()
        model = load_model(model_path_)
        model.eval()
        _MODEL_CACHE = model
    return _MODEL_CACHE


def score_delay_bandwidth(delay, bandwidth, model=None):
    """Return scalar score for given delay/bandwidth pair."""
    model = model or get_model()
    with torch.no_grad():
        features = torch.tensor([[delay, bandwidth]], dtype=torch.float32)
        score = model(features).item()
    return score

def evaluate():
    model = load_model(model_path_)
    model.eval()
    with torch.no_grad():
        sample_input = torch.tensor([[500.0, 100.0], [20.0, 1000.0]])  # [delay, bandwidth]
        ratios = sample_input[:, 1] / (sample_input[:, 0].abs() + 1e-6)
        output = model(sample_input)
        print(f'Input ratios: {ratios}')
        print(f'Evaluation output: {output.squeeze()}')

if __name__ == '__main__':
    train()
    # evaluate()