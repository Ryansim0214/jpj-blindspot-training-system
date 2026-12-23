"""Educational synthetic classifier, not a validated prediction of JPJ results."""
import numpy as np
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
FEATURES = ['blindspot_compliance_rate', 'checklist_completion_rate', 'total_practice_duration_minutes', 'avg_instructor_demerit_score']
WEIGHTS = np.array([.5, .15, .2, .15])
TRAINING_SEED = 42
VALIDATION_SEED = 2026


def synthetic_examples(seed, count):
    rng = np.random.default_rng(seed)
    features = rng.uniform(0, 1, (count, len(FEATURES)))
    quality = features @ np.array([.5, .15, .2, -.15]) + .15
    labels = (quality + rng.normal(0, .035, count) >= .8).astype(int)
    return features, labels


class ReadinessPredictor:
    def __init__(self):
        x, y = synthetic_examples(TRAINING_SEED, 6000)
        self.pipeline = Pipeline([('scale', StandardScaler()), ('model', LogisticRegression(C=1., max_iter=1000, random_state=42))])
        self.pipeline.fit(x, y)
    def coefficients(self):
        scale = self.pipeline.named_steps['scale']
        model = self.pipeline.named_steps['model']
        coefficients = (model.coef_[0] / scale.scale_).tolist()
        intercept = float(model.intercept_[0] - np.dot(model.coef_[0], scale.mean_ / scale.scale_))
        return coefficients, intercept

    def predict(self, metrics, evidence=True, mandatory_failure=False):
        x = np.array([metrics[FEATURES[0]] / 100, metrics[FEATURES[1]] / 100, min(metrics[FEATURES[2]] / 300, 1), min(metrics[FEATURES[3]] / 100, 1)])
        fallback = float(np.dot(WEIGHTS, [x[0], x[1], x[2], 1 - x[3]]) * 100)
        coefficients, intercept = self.coefficients()
        method = 'synthetic logistic regression'
        try:
            score = float(self.pipeline.predict_proba(x.reshape(1, -1))[0, 1] * 100)
        except (ValueError, FloatingPointError):
            score, method = fallback, 'weighted fallback'
        if not evidence or mandatory_failure:
            score = 0.
        return dict(score=round(score, 2), eligible=score >= 80 and evidence and not mandatory_failure, metrics=metrics, normalized=x.tolist(), coefficients=coefficients, intercept=intercept, fallback_score=round(fallback, 2), method=method, evidence=evidence, mandatory_failure=mandatory_failure,
                    explanation='Synthetic training labels are educational assumptions, not measured exam outcomes. p = sigmoid(intercept + Σ coefficient × normalized feature). Duration saturates at 300 minutes; demerits at 100 points.',
                    improvements=[label for condition, label in [(x[0] < .9, 'Improve blind-spot compliance to at least 90%.'), (x[1] < 1, 'Complete every pre-drive checklist.'), (x[2] < 1, 'Build up to 300 minutes of recorded practice.'), (x[3] > .05, 'Reduce instructor demerits below 5 per session.'), (not evidence, 'Finish a supervised session with at least one scored blind-spot check.'), (mandatory_failure, 'Complete a newer supervised session without a mandatory failure.')] if condition])
predictor = ReadinessPredictor()

def probability_percent(fraction):
    """Convert a probability in [0,1] to API percentage points exactly once."""
    return round(100 * float(np.clip(fraction, 0., 1.)), 2)

def theory_probability(scores, accuracies, pass_percent):
    """Recent mean, dispersion, trend and weakest topic relative to the school pass mark."""
    if not scores:
        return None
    recent = np.array(scores[-5:], dtype=float)
    mean = float(recent.mean())
    trend = (recent[-1] - recent[0]) / max(1, len(recent) - 1)
    adjusted = .8 * mean + .2 * min(accuracies, default=mean) - .2 * recent.std() + .15 * trend
    return probability_percent(1 / (1 + np.exp(-(adjusted - pass_percent) / 10)))

def overall(practical, theory_average, gate):
    practical['practical_score'] = practical['score']
    practical['theory_score_avg'] = theory_average
    if theory_average is not None and practical['evidence'] and not practical['mandatory_failure']:
        practical['score'] = round(.8 * practical['score'] + .2 * theory_average, 2)
    practical.update(booking_gate=gate, eligible=practical['score'] >= gate and practical['evidence'] and not practical['mandatory_failure'])
    return practical


def evaluation_report():
    """Evaluate the existing fitted pipeline on a fresh fixed-seed synthetic sample."""
    from sklearn.metrics import accuracy_score, confusion_matrix, precision_recall_fscore_support

    features, labels = synthetic_examples(VALIDATION_SEED, 10000)
    predicted = predictor.pipeline.predict(features)
    tn, fp, fn, tp = confusion_matrix(labels, predicted, labels=[0, 1]).ravel()
    precision, recall, f1, _ = precision_recall_fscore_support(labels, predicted, average='binary', zero_division=0)
    weights, intercept = predictor.coefficients()
    return '\n'.join([
        '# Practical readiness model evaluation', '',
        f'The pipeline fitted its scaler and logistic regression on 6,000 synthetic rows (seed {TRAINING_SEED}).',
        f'Validation used {len(labels):,} independently generated rows (seed {VALIDATION_SEED}) from the same label rule.',
        'A predicted probability of 0.5 or higher selects class 1 (ready). The application applies additional booking rules.',
        'Only synthetic labels were evaluated. Accuracy on actual JPJ examinations is unknown.', '',
        '## Coefficients on normalized inputs', '',
        '| Feature | Coefficient |', '| --- | ---: |',
        *(f'| {name} | {weight:.6f} |' for name, weight in zip(FEATURES, weights)),
        f'| Intercept | {intercept:.6f} |', '',
        'Rates are divided by 100. Practice minutes divided by 300 and demerits divided by 100 are capped at 1.', '',
        '## Independent validation', '',
        '| Metric | Value |', '| --- | ---: |',
        f'| Accuracy | {accuracy_score(labels, predicted):.4f} |', f'| Precision (ready) | {precision:.4f} |',
        f'| Recall (ready) | {recall:.4f} |', f'| F1-score (ready) | {f1:.4f} |', '',
        '## Confusion matrix', '', '| Actual class | Predicted unready | Predicted ready |',
        '| --- | ---: | ---: |', f'| Unready | {tn} | {fp} |', f'| Ready | {fn} | {tp} |', '',
        f'Class imbalance: {tp + fn} of {len(labels):,} validation rows are ready ({labels.mean():.2%}).',
        f'Always predicting unready achieves {1-labels.mean():.2%} accuracy. Read the positive-class metrics alongside accuracy.'
    ])
