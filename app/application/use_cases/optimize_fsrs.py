import math
from collections import defaultdict

import fsrs

from app.domain.fsrs import FSRSOptimizeRequest, FSRSOptimizeResponse, ReviewLogInput

MIN_REVIEWS_FOR_OPTIMIZATION = 20

# Safe FSRS-5/6 bounds matching official open-spaced-repetition constraints
_LOWER_BOUNDS = (
    0.01,
    0.05,
    0.10,
    0.50,
    1.00,
    0.10,
    0.10,
    0.001,
    0.01,
    0.00,
    0.01,
    0.10,
    0.01,
    0.01,
    0.10,
    0.01,
    1.00,
    0.01,
    0.01,
    0.01,
    0.05,
)
_UPPER_BOUNDS = (
    10.0,
    20.0,
    40.0,
    100.0,
    10.0,
    5.0,
    5.0,
    0.75,
    4.50,
    0.80,
    3.50,
    5.00,
    0.25,
    0.90,
    4.00,
    1.00,
    6.00,
    2.00,
    2.00,
    0.80,
    0.80,
)


def _clamp_params(params: list[float]) -> list[float]:
    return [
        round(max(low, min(high, val)), 6)
        for val, low, high in zip(params, _LOWER_BOUNDS, _UPPER_BOUNDS, strict=False)
    ]


def _predict_retrievability(elapsed_days: float, stability: float, decay: float) -> float:
    safe_s = max(0.05, stability)
    safe_t = max(0.0, elapsed_days)
    factor = 0.9 ** (-1.0 / decay) - 1.0
    r = (1.0 + factor * safe_t / safe_s) ** (-decay)
    return max(1e-6, min(1.0 - 1e-6, r))


def _evaluate_sequence_log_loss(
    grouped_logs: dict[str, list[ReviewLogInput]],
    params: list[float],
) -> float:
    """Compute mean binary cross-entropy loss across card review histories using FSRS power-law."""
    w0, w1, w2, w3 = params[0], params[1], params[2], params[3]
    w8 = params[8]
    w11 = params[11]
    decay = max(0.05, params[20])

    total_loss = 0.0
    count = 0

    for card_logs in grouped_logs.values():
        stability: float | None = None
        for log in card_logs:
            rating = log.rating
            y = 0.0 if rating == 1 else 1.0
            elapsed = max(0.0, log.elapsed_days)

            if stability is not None and elapsed > 0.0:
                pred_r = _predict_retrievability(elapsed, stability, decay)
                loss = -(y * math.log(pred_r) + (1.0 - y) * math.log(1.0 - pred_r))
                total_loss += loss
                count += 1

            # Update internal stability estimate
            if stability is None:
                init_map = {1: w0, 2: w1, 3: w2, 4: w3}
                stability = init_map.get(rating, w2)
            elif rating == 1:
                stability = max(0.1, stability * (0.35 / max(0.2, w11)))
            else:
                r_now = _predict_retrievability(elapsed, stability, decay)
                bonus = 1.0 + math.exp(w8) * (1.0 - r_now) * (
                    0.25 if rating == 2 else 0.55 if rating == 3 else 0.85
                )
                stability = max(0.1, stability * max(1.05, bonus))

    if count == 0:
        # Fallback: calibrate directly on pass rate across logs
        passes = sum(1 for logs in grouped_logs.values() for log in logs if log.rating > 1)
        total = sum(len(logs) for logs in grouped_logs.values())
        empirical_p = max(0.05, min(0.95, passes / max(1, total)))
        pred = _predict_retrievability(1.0, max(0.1, w2), decay)
        return -(empirical_p * math.log(pred) + (1.0 - empirical_p) * math.log(1.0 - pred))

    return total_loss / count


class OptimizeFSRSUseCase:
    def execute(self, request: FSRSOptimizeRequest) -> FSRSOptimizeResponse:
        default_params = [round(float(p), 6) for p in fsrs.Scheduler().parameters]
        review_count = len(request.review_logs)

        if review_count < MIN_REVIEWS_FOR_OPTIMIZATION:
            return FSRSOptimizeResponse(
                deck_id=request.deck_id,
                parameters=default_params,
                method="default_insufficient_data",
                review_count=review_count,
                loss_before=None,
                loss_after=None,
                message=(
                    f"Histórico insuficiente ({review_count} revisões). "
                    f"Complete pelo menos {MIN_REVIEWS_FOR_OPTIMIZATION} revisões neste deck "
                    "para otimizar os pesos FSRS; mantendo parâmetros padrão."
                ),
            )

        grouped: dict[str, list[ReviewLogInput]] = defaultdict(list)
        for log in sorted(request.review_logs, key=lambda item: item.reviewed_at):
            grouped[log.card_id].append(log)

        params = list(default_params)
        loss_before = _evaluate_sequence_log_loss(grouped, params)
        best_params = list(params)
        best_loss = loss_before

        # Coordinate finite-difference gradient descent on key FSRS stability/decay weights
        tunable_indices = (0, 1, 2, 3, 8, 11, 20)
        learning_rate = 0.25
        eps = 1e-3

        for _epoch in range(18):
            grads: dict[int, float] = {}
            for idx in tunable_indices:
                plus = list(params)
                minus = list(params)
                plus[idx] = min(_UPPER_BOUNDS[idx], params[idx] + eps)
                minus[idx] = max(_LOWER_BOUNDS[idx], params[idx] - eps)
                span = plus[idx] - minus[idx]
                if span <= 0:
                    grads[idx] = 0.0
                    continue
                l_plus = _evaluate_sequence_log_loss(grouped, plus)
                l_minus = _evaluate_sequence_log_loss(grouped, minus)
                grads[idx] = (l_plus - l_minus) / span

            candidate = list(params)
            for idx, grad in grads.items():
                step = max(-0.5, min(0.5, learning_rate * grad))
                candidate[idx] = params[idx] - step
            candidate = _clamp_params(candidate)

            candidate_loss = _evaluate_sequence_log_loss(grouped, candidate)
            if candidate_loss < best_loss:
                best_loss = candidate_loss
                best_params = list(candidate)
                params = candidate
            else:
                learning_rate *= 0.5
                if learning_rate < 1e-3:
                    break

        # Validate resulting parameters against official fsrs.Scheduler
        try:
            fsrs.Scheduler(parameters=tuple(best_params))
        except Exception:
            best_params = default_params
            best_loss = loss_before

        return FSRSOptimizeResponse(
            deck_id=request.deck_id,
            parameters=best_params,
            method="gradient_retention_calibration",
            review_count=review_count,
            loss_before=round(loss_before, 6),
            loss_after=round(best_loss, 6),
            message=(
                f"Pesos FSRS calibrados com sucesso usando {review_count} revisões "
                f"(log-loss: {loss_before:.4f} → {best_loss:.4f})."
            ),
        )
