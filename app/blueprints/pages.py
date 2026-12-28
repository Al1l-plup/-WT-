"""HTML-страницы (навигация по разделам)."""
from flask import Blueprint, render_template

from app.blueprints.weld_map3d import models
from app.gun_view import shows_gun, shows_params

bp = Blueprint('pages', __name__)


@bp.route('/')
def index(): return render_template('index.html')


@bp.route('/maintenance')
def maintenance(): return render_template('maintenance.html')


@bp.route('/defects')
def defects_page(): return render_template('defects.html', guns=shows_gun())


@bp.route('/analytics')
def analytics_page(): return render_template('analytics.html')


@bp.route('/workers')
def workers_page(): return render_template('workers.html')


@bp.route('/explorer')
def explorer_page():
    return render_template('explorer.html', weld3d=bool(models()) and shows_params(), guns=shows_gun(), params=shows_params())
