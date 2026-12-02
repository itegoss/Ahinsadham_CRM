import logging
from django.shortcuts import render

logger = logging.getLogger(__name__)

ERROR_DEFAULTS = {
    400: (
        "Bad Request",
        "Your request could not be processed. Please check and try again.",
    ),
    403: (
        "Access Denied",
        "You do not have permission to view this page.",
    ),
    404: (
        "Page Not Found",
        "The page you are looking for does not exist or may have been moved.",
    ),
    500: (
        "Something Went Wrong",
        "We ran into an unexpected problem. Please try again in a moment.",
    ),
}


def render_simple_error(request, status_code=500, title=None, message=None):
    default_title, default_message = ERROR_DEFAULTS.get(status_code, ERROR_DEFAULTS[500])
    context = {
        "error_code": status_code,
        "error_title": title or default_title,
        "error_message": message or default_message,
    }
    return render(request, "error.html", context, status=status_code)


def custom_bad_request(request, exception=None):
    return render_simple_error(request, status_code=400)


def custom_permission_denied(request, exception=None):
    return render_simple_error(request, status_code=403)


def custom_page_not_found(request, exception=None):
    return render_simple_error(request, status_code=404)


def custom_server_error(request):
    return render_simple_error(request, status_code=500)
