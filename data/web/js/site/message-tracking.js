$(function () {
  var tr = lang_tracking;
  var status = $('#tracking-status');
  var transport = $('#tracking-transport');
  var destination = $('#tracking-destination');
  var filters = status.add(transport).add(destination);
  var search = $('#tracking-search');
  var windowLabel = $('#tracking-window');
  var table, request, searchTimer, rows = [];
  var colors = {
    sent: 'success', delivered: 'success', deferred: 'warning', temporary: 'warning',
    greylisted: 'warning', rejected: 'danger', bounced: 'danger', expired: 'danger',
    discarded: 'secondary', incomplete: 'secondary', queued: 'info'
  };

  function date(time) {
    return new Date(time * 1000).toLocaleString(LOCALE, DATETIME_FORMAT);
  }

  function duration(seconds) {
    var hours = Math.floor(seconds / 3600);
    var minutes = Math.floor(seconds % 3600 / 60);
    return (hours ? hours + ' ' + tr.hours_short + ' ' : '') +
      (minutes ? minutes + ' ' + tr.minutes_short + ' ' : '') +
      (seconds % 60).toLocaleString(LOCALE, {maximumFractionDigits: 3}) + ' ' + tr.seconds_short;
  }

  function badge(type) {
    return $('<span class="badge text-wrap">').addClass('text-bg-' + colors[type]).text(tr[type]);
  }

  function envelope(row) {
    var sender = row.sender === '' ? '<>' : row.sender;
    var cell = $('<div class="text-break">');
    $('<div>').text(sender || '—').appendTo(cell);
    $('<div class="fw-semibold">').text('→ ' + (row.recipient || '—')).appendTo(cell);
    return cell;
  }

  function outcome(row) {
    if (row.delivery) return row.delivery.action;
    return row.status === 'sent' && row.events[row.events.length - 1].transport === 'smtp' ? 'remote_server' : '';
  }

  function history(row) {
    var box = $('<div class="p-2 text-break">');
    var info = [row.id || 'NOQUEUE'];
    if (row.message_id) info.push('Message-ID: <' + row.message_id + '>');
    if (row.original) info.push(tr.original + ': ' + row.original);
    if (row.size !== null) info.push(row.size.toLocaleString() + ' B');
    if (row.sender === null || row.recipient === null) info.push(tr.partial);
    var timeline = row.events;
    if (row.delivery) {
      timeline = timeline.concat(row.delivery).sort(function (a, b) { return a.time - b.time; });
    }
    if (row.time > timeline[0].time) info.push(tr.elapsed + ': ' + duration(row.time - timeline[0].time));
    $('<div class="small mb-2">').text(info.join(' · ')).appendTo(box);

    timeline.forEach(function (event) {
      var item = $('<div class="d-flex flex-wrap gap-2 align-items-center mb-1">').appendTo(box);
      $('<span>').text(date(event.time)).appendTo(item);
      if (event.action) {
        $('<strong>').text('Dovecot · ' + tr[event.action]).appendTo(item);
        return;
      }
      if (event.possible_match) $('<em>').text(tr.possible).appendTo(item);
      item.append(badge(event.type));
      var detail = [event.id, event.transport, event.smtp, event.dsn].filter(Boolean);
      if (event.reason) detail.push(tr[event.reason]);
      if (event.delay != null) detail.push(tr.delay + ': ' + duration(event.delay));
      if (event.remote_id) detail.push(tr.remote + ': ' + event.remote_id);
      $('<span class="small">').text(detail.join(' · ')).appendTo(item);
    });
    return box;
  }

  function initTable() {
    table = $('#tracking-results').DataTable({
      // The timeline owns the child row. Keep all fields visible in the stacked mobile layout.
      responsive: false,
      stateSave: false,
      searching: false,
      autoWidth: false,
      deferRender: true,
      pageLength: log_pagination_size,
      language: lang_datatables,
      order: [[0, 'desc']],
      columns: [
        {title: tr.time, data: 'time', render: function (time, type) {
          if (type !== 'display') return time;
          return $('<button type="button" class="btn btn-link p-0 text-start" aria-expanded="false">')
            .attr('aria-label', tr.details + ' ' + date(time)).text('▸ ' + date(time)).prop('outerHTML');
        }},
        {title: tr.sender + ' → ' + tr.recipient, data: 'recipient', defaultContent: '', render: function (value, type, row) {
          return type === 'display' ? envelope(row).prop('outerHTML') : value;
        }},
        {title: tr.status, data: 'status', render: function (value, type, row) {
          if (type !== 'display') return tr[value];
          var cell = $('<div>').append(badge(value));
          if (row.events[0].possible_match) $('<div class="small">').text(tr.possible).appendTo(cell);
          return cell.html();
        }},
        {title: tr.destination, data: null, render: function (value, type, row) {
          var label = tr[outcome(row)] || '—';
          if (type !== 'display') return label;
          return $('<div>').text(label).prop('outerHTML');
        }}
      ]
    });

    $('#tracking-results tbody').on('click', 'button', function () {
      var row = table.row($(this).closest('tr'));
      var show = !row.child.isShown();
      if (show) row.child(history(row.data())).show();
      else row.child.remove();
      $(this).attr('aria-expanded', String(show)).text((show ? '▾ ' : '▸ ') + date(row.data().time));
    });
  }

  function filterRows() {
    clearTimeout(searchTimer);
    var state = status.val(), target = destination.val(), via = transport.val();
    var query = search.val().trim().toLowerCase();
    var selected = rows.filter(function (row) {
      return (!state || row.status === state) &&
        (!target || outcome(row) === target) &&
        (!via || row.events.some(function (e) { return e.transport === via; })) &&
        (!query || row.searchText.includes(query));
    });
    table.clear().rows.add(selected).draw();
  }

  function load() {
    if (!table) initTable();
    resetResults();
    windowLabel.text(tr.loading);
    request = $.getJSON('/api/v1/get/message-tracking/' + $('#tracking-count').val())
      .done(function (data) {
        if (!data || !data.dovecot || !Array.isArray(data.rows)) {
          windowLabel.text(tr.error);
          return;
        }
        rows = data.rows;
        rows.forEach(function (row) {
          var fields = [row.sender, row.recipient, row.original, row.id, row.message_id];
          row.events.forEach(function (e) { fields.push(e.id, e.remote_id, e.smtp, e.dsn); });
          row.searchText = fields.join(' ').toLowerCase();
        });
        windowLabel.empty();
        function showRange(name, log) {
          var range = log.start === null ? '—' : date(log.start) + ' – ' + date(log.end);
          $('<div>').text(name + ' (' + log.lines + '): ' + range).appendTo(windowLabel);
        }
        showRange('Postfix', data);
        if (data.dovecot.lines) showRange('Dovecot', data.dovecot);
        filterRows();
      })
      .fail(function (_, reason) {
        if (reason !== 'abort') windowLabel.text(tr.error);
      })
      .always(function () { request = null; });
  }

  function resetResults() {
    clearTimeout(searchTimer);
    if (request) request.abort();
    rows = [];
    if (table) table.clear().draw();
    windowLabel.empty();
  }

  function clearTracking() {
    search.add(filters).val('');
    resetResults();
  }

  // Keep native selects so a reset also clears the visible filter labels.
  $('#tracking-panel select').selectpicker('destroy');
  function options(select, keys) {
    keys.forEach(function (key) {
      select.append(new Option(select === transport ? key.toUpperCase() : tr[key], key));
    });
  }
  options(status, Object.keys(colors).filter(function (key) { return key !== 'queued'; }));
  options(transport, ['smtp', 'lmtp', 'local', 'virtual', 'pipe', 'error', 'retry', 'discard']);
  options(destination, ['inbox', 'junk', 'other_folder', 'redirected', 'sieve_discard', 'remote_server']);
  $('[data-bs-target="#tab-message-tracking"]').on('shown.bs.tab', load).on('hidden.bs.tab', clearTracking);
  if ($('#tab-message-tracking').hasClass('active')) load();
  $(window).on('pagehide', clearTracking);
  $(window).on('pageshow', function (event) {
    if (event.originalEvent.persisted && $('#tab-message-tracking').hasClass('active')) load();
  });
  $('#tracking-refresh').on('click', load);
  $('#tracking-count').on('change', load);
  search.on('input', function () {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(filterRows, 200);
  });
  filters.on('change', filterRows);
});
