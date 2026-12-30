import math
from collections import defaultdict

import fsrs
import fsrs.scheduler as fsrs_scheduler

from app.domain.fsrs import FSRSOptimizeRequest, FSRSOptimizeResponse, ReviewLogInput

MIN_REVIEWS_FOR_OPTIMIZATION = 20

# Official FSRS-6 parameter bounds matching fsrs.scheduler exactly
_LOWER_BOUNDS = tuple(float(v) for v in fsrs_scheduler.LOWER_BOUNDS_PARAMETERS)
_UPPER_BOUNDS = tuple(float(v) for v in fsrs_scheduler.UPPER_BOUNDS_PARAMETERS)


def _clamp_params(params: list[float]) -> list[float]:
    return [
        round(max(low, min(high, val)), 6)
        for val, low, high in zip(params, _LOWER_BOUNDS, _UPPER_BOUNDS, strict=True)
    ]


def _predict_retrievability(elapsed_days: float, stability: float, decay: float) -> float:
    safe_s = max(0.01, stability)
    safe_t = max(0.0, elapsed_days)
    factor = 0.9 ** (-1.0 / decay) - 1.0
    r = (1.0 + factor * safe_t / safe_s) ** (-decay)
    return max(1e-6, min(1.0 - 1e-6, r))


def _initial_difficulty(params: list[float], rating: int, *, clamp: bool = True) -> float:
    d = params[4] - (math.e ** (params[5] * (rating - 1))) + 1.0
    if clamp:
        return max(1.0, min(10.0, d))
    return d


def _next_difficulty(params: list[float], difficulty: float, rating: int) -> float:
    arg_1 = _initial_difficulty(params, 4, clamp=False)
    delta_difficulty = -(params[6] * (rating - 3))
    arg_2 = difficulty + ((10.0 - difficulty) * delta_difficulty / 9.0)
    next_d = params[7] * arg_1 + (1.0 - params[7]) * arg_2
    return max(1.0, min(10.0, next_d))


def _evaluate_sequence_log_loss(
    grouped_logs: dict[str, list[ReviewLogInput]],
    params: list[float],
) -> tuple[float, int]:
    """Compute mean binary cross-entropy loss across long-term FSRS-6 review transitions."""
    decay = max(0.1, params[20])
    total_loss = 0.0
    count = 0

    for card_logs in grouped_logs.values():
        stability: float | None = None
        difficulty: float | None = None

        for log in card_logs:
            rating = log.rating
            y = 0.0 if rating == 1 else 1.0
            elapsed = max(0.0, log.elapsed_days)

            # Skip intra-day learning/relearning steps when evaluating long-term memory stability
            if log.state_before in ("learning", "relearning") and elapsed <= 0.0:
                if stability is None:
                    stability = (
                        log.stability_before
                        if log.stability_before and log.stability_before > 0.0
                        else params[rating - 1]
                    )
                if difficulty is None:
                    difficulty = (
                        log.difficulty_before
                        if log.difficulty_before and 1.0 <= log.difficulty_before <= 10.0
                        else _initial_difficulty(params, rating)
                    )
                continue

            if stability is None and log.stability_before and log.stability_before > 0.0:
                stability = log.stability_before
            if (
                difficulty is None
                and log.difficulty_before
                and 1.0 <= log.difficulty_before <= 10.0
            ):
                difficulty = log.difficulty_before

            if stability is not None and elapsed > 0.0:
                pred_r = _predict_retrievability(elapsed, stability, decay)
                loss = -(y * math.log(pred_r) + (1.0 - y) * math.log(1.0 - pred_r))
                total_loss += loss
                count += 1

            # Update FSRS-6 stability & difficulty using official formulas (w11 in numerator)
            if stability is None or log.state_before == "new":
                stability = max(0.01, params[rating - 1])
                difficulty = _initial_difficulty(params, rating)
            else:
                cur_d = difficulty if difficulty is not None else 5.0
                r_now = _predict_retrievability(elapsed, stability, decay)
                if rating == 1:
                    next_forget_long = (
                        params[11]
                        * (cur_d ** -params[12])
                        * (((stability + 1.0) ** params[13]) - 1.0)
                        * math.exp((1.0 - r_now) * params[14])
                    )
                    next_forget_short = stability / math.exp(params[17] * params[18])
                    stability = max(0.01, min(next_forget_long, next_forget_short))
                else:
                    hard_penalty = params[15] if rating == 2 else 1.0
                    easy_bonus = params[16] if rating == 4 else 1.0
                    stability = max(
                        0.01,
                        stability
                        * (
                            1.0
                            + math.exp(params[8])
                            * (11.0 - cur_d)
                            * (stability ** -params[9])
                            * (math.exp((1.0 - r_now) * params[10]) - 1.0)
                            * hard_penalty
                            * easy_bonus
                        ),
                    )
                difficulty = _next_difficulty(params, cur_d, rating)

    if count == 0:
        return 0.0, 0

    return total_loss / count, count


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
        loss_before, evaluatable_count = _evaluate_sequence_log_loss(grouped, params)
        if evaluatable_count == 0:
            return FSRSOptimizeResponse(
                deck_id=request.deck_id,
                parameters=default_params,
                method="default_insufficient_data",
                review_count=review_count,
                loss_before=None,
                loss_after=None,
                message=(
                    "Histórico insuficiente de intervalos multi-dia para calibrar retenção; "
                    "mantendo parâmetros padrão."
                ),
            )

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
                l_plus, _ = _evaluate_sequence_log_loss(grouped, plus)
                l_minus, _ = _evaluate_sequence_log_loss(grouped, minus)
                grads[idx] = (l_plus - l_minus) / span

            candidate = list(params)
            for idx, grad in grads.items():
                step = max(-0.5, min(0.5, learning_rate * grad))
                candidate[idx] = params[idx] - step
            candidate = _clamp_params(candidate)

            candidate_loss, _ = _evaluate_sequence_log_loss(grouped, candidate)
            if candidate_loss < best_loss:
                best_loss = candidate_loss
                best_params = list(candidate)
                params = candidate
            else:
                learning_rate *= 0.5
                if learning_rate < 1e-3:
                    break

        # Validate resulting parameters against official fsrs.Scheduler; never fake success
        try:
            fsrs.Scheduler(parameters=tuple(best_params))
        except Exception:
            return FSRSOptimizeResponse(
                deck_id=request.deck_id,
                parameters=default_params,
                method="default_insufficient_data",
                review_count=review_count,
                loss_before=round(loss_before, 6),
                loss_after=round(loss_before, 6),
                message=(
                    "Não foi possível encontrar calibração válida melhor que os parâmetros "
                    "padrão; mantendo parâmetros padrão."
                ),
            )

        if best_loss >= loss_before - 1e-9:
            return FSRSOptimizeResponse(
                deck_id=request.deck_id,
                parameters=default_params,
                method="default_insufficient_data",
                review_count=review_count,
                loss_before=round(loss_before, 6),
                loss_after=round(loss_before, 6),
                message=(
                    "Os parâmetros padrão já oferecem o melhor ajuste para este histórico; "
                    "mantendo parâmetros padrão."
                ),
            )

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
