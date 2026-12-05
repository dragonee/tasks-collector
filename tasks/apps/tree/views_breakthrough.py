from datetime import MAXYEAR, MINYEAR

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Prefetch
from django.forms import inlineformset_factory
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response as RestResponse

from .forms import BreakthroughForm, ProjectedOutcomeEvolvedForm, ProjectedOutcomeForm
from .models import (
    Breakthrough,
    EventStream,
    HabitRole,
    HabitTracked,
    ProjectedOutcome,
    ProjectedOutcomeClosed,
    ProjectedOutcomeEvolved,
    ProjectedOutcomeMade,
    ProjectedOutcomeMoved,
)
from .services.breakthrough.operations import (
    close_projected_outcome,
    evolve_projected_outcome,
    move_projected_outcome_to_next_year,
)
from .services.habits.roles import habit_for
from .views_sharing import sharing_context


@login_required
def breakthrough(request, year):
    # The page also filters by last_year and links to year - 1 and year + 1,
    # all of which have to be valid datetime years.
    if not MINYEAR < year < MAXYEAR:
        raise Http404("Year out of range")

    review_mode = request.GET.get("review", "1") == "1"
    last_year = year if review_mode else year - 1

    try:
        breakthrough = Breakthrough.objects.get(user=request.user, slug=f"{year}")
    except Breakthrough.DoesNotExist:
        breakthrough = Breakthrough(user=request.user, slug=f"{year}")

    ProjectedOutcomeFormSet = inlineformset_factory(
        Breakthrough, ProjectedOutcome, form=ProjectedOutcomeForm, extra=1
    )
    # The inline formset scopes this to the breakthrough itself, and to
    # nothing while the breakthrough is unsaved (a year not started yet).
    projected_outcome_queryset = ProjectedOutcome.objects.order_by(
        "resolved_by"
    ).prefetch_related("projectedoutcomeevolved_set")

    if request.method == "POST":
        form = BreakthroughForm(request.POST, instance=breakthrough)
        formset = ProjectedOutcomeFormSet(
            request.POST,
            instance=breakthrough,
            queryset=projected_outcome_queryset,
        )

        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                form.save()
                formset.save()

            url = reverse("breakthrough", args=[year])
            return redirect(f"{url}?review={'1' if review_mode else '0'}")
    else:
        form = BreakthroughForm(instance=breakthrough)
        formset = ProjectedOutcomeFormSet(
            instance=breakthrough,
            queryset=projected_outcome_queryset,
        )

    breakthrough_habits = HabitTracked.objects.filter(
        published__year=last_year,
        habit=habit_for(request.user, HabitRole.Role.BREAKTHROUGH),
    ).select_related("habit")

    # Get closed and moved ProjectedOutcomes for this year's breakthrough
    if breakthrough.pk:
        # A closed outcome's notes are in its stream: closing cleared their
        # link to the outcome, and notes go on after it.
        closed_outcomes = (
            ProjectedOutcomeClosed.objects.filter(breakthrough=breakthrough)
            .order_by("-published")
            .prefetch_related(
                Prefetch(
                    "event_stream__events",
                    queryset=ProjectedOutcomeEvolved.objects.order_by("published"),
                    to_attr="evolved_events",
                )
            )
        )
        moved_outcomes = ProjectedOutcomeMoved.objects.filter(
            old_breakthrough=breakthrough
        ).order_by("-published")
    else:
        closed_outcomes = ProjectedOutcomeClosed.objects.none()
        moved_outcomes = ProjectedOutcomeMoved.objects.none()

    return render(
        request,
        "tree/breakthrough.html",
        {
            "year": year,
            "last_year": last_year,
            "review_mode": review_mode,
            "breakthrough_habits": breakthrough_habits,
            "form": form,
            "formset": formset,
            "closed_outcomes": closed_outcomes,
            "moved_outcomes": moved_outcomes,
            # Outcomes others share with the user, by the name they started with.
            "shared_outcomes": ProjectedOutcomeMade.objects.visible_to(request.user)
            .exclude(event_stream__created_by=request.user)
            .select_related("event_stream__created_by")
            .order_by("resolved_by"),
        },
    )


@login_required
def projected_outcome_events_history(request, event_stream_id):
    """Display the event history for a specific ProjectedOutcome by event_stream_id"""
    from .presentation import ProjectedOutcomePresentation

    # Only streams the user can access; others look like unknown ones.
    stream = (
        EventStream.objects.visible_to(request.user)
        .filter(pk=event_stream_id, type=EventStream.Type.PROJECTED_OUTCOME)
        .select_related("created_by")
        .first()
    )
    if stream is None:
        raise Http404("No projected outcome with this event stream")

    # Create a presentation object that handles both active and complete scenarios
    try:
        presentation = ProjectedOutcomePresentation.from_event_stream_id(
            event_stream_id
        )
    except ValueError:
        # No ProjectedOutcomeMade in the stream: unknown or foreign stream id.
        raise Http404("No projected outcome with this event stream")

    return render(
        request,
        "tree/projected_outcome_events_history.html",
        {
            "presentation": presentation,
            **sharing_context(request, stream),
            "shared_by": (
                None if stream.created_by_id == request.user.id else stream.created_by
            ),
            # Legacy context for backwards compatibility (can be removed once template is updated)
            "projected_outcome": presentation.active_instance,
            "latest_closed_event": (
                presentation.closed_events[-1] if presentation.closed_events else None
            ),
            "all_events": presentation.events,
            "made_events": presentation.made_events,
            "redefined_events": presentation.redefined_events,
            "rescheduled_events": presentation.rescheduled_events,
            "closed_events": presentation.closed_events,
            "moved_events": presentation.moved_events,
            "evolved_events": presentation.evolved_events,
        },
    )


@api_view(["POST"])
def projected_outcome_close(request, projected_outcome_id):
    projected_outcome = get_object_or_404(
        ProjectedOutcome.objects.owned_by(request.user), pk=projected_outcome_id
    )

    close_projected_outcome(projected_outcome, created_by=request.user)

    response = RestResponse({"ok": True}, status=status.HTTP_200_OK)
    response["HX-Redirect"] = reverse(
        "breakthrough", args=[projected_outcome.breakthrough.slug]
    )

    return response


@require_POST
@login_required
def projected_outcome_evolve(request, event_stream_id):
    """Add a note to an outcome, open or closed (keyed by its stream, which
    stays when a closed outcome is deleted)."""
    stream = get_object_or_404(
        EventStream.objects.owned_by(request.user),
        pk=event_stream_id,
        type=EventStream.Type.PROJECTED_OUTCOME,
    )

    form = ProjectedOutcomeEvolvedForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Invalid note")

    try:
        evolve_projected_outcome(
            stream, form.cleaned_data["note"], created_by=request.user
        )
    except ProjectedOutcomeClosed.DoesNotExist:
        raise Http404("No projected outcome with this event stream")

    return render(
        request,
        "tree/breakthrough/evolved_list.html",
        {
            "evolved_events": ProjectedOutcomeEvolved.objects.filter(
                event_stream=stream
            ).order_by("published"),
            "event_stream_id": stream.pk,
        },
    )


@api_view(["POST"])
def projected_outcome_move(request, projected_outcome_id):
    projected_outcome = get_object_or_404(
        ProjectedOutcome.objects.owned_by(request.user), pk=projected_outcome_id
    )

    old_breakthrough = projected_outcome.breakthrough

    move_projected_outcome_to_next_year(projected_outcome, created_by=request.user)

    response = RestResponse({"ok": True}, status=status.HTTP_200_OK)
    response["HX-Redirect"] = reverse("breakthrough", args=[old_breakthrough.slug])

    return response
