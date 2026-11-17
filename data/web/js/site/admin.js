// Base64 functions
var Base64={_keyStr:"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=",encode:function(r){var t,e,o,a,h,n,c,d="",C=0;for(r=Base64._utf8_encode(r);C<r.length;)a=(t=r.charCodeAt(C++))>>2,h=(3&t)<<4|(e=r.charCodeAt(C++))>>4,n=(15&e)<<2|(o=r.charCodeAt(C++))>>6,c=63&o,isNaN(e)?n=c=64:isNaN(o)&&(c=64),d=d+this._keyStr.charAt(a)+this._keyStr.charAt(h)+this._keyStr.charAt(n)+this._keyStr.charAt(c);return d},decode:function(r){var t,e,o,a,h,n,c="",d=0;for(r=r.replace(/[^A-Za-z0-9\+\/\=]/g,"");d<r.length;)t=this._keyStr.indexOf(r.charAt(d++))<<2|(a=this._keyStr.indexOf(r.charAt(d++)))>>4,e=(15&a)<<4|(h=this._keyStr.indexOf(r.charAt(d++)))>>2,o=(3&h)<<6|(n=this._keyStr.indexOf(r.charAt(d++))),c+=String.fromCharCode(t),64!=h&&(c+=String.fromCharCode(e)),64!=n&&(c+=String.fromCharCode(o));return c=Base64._utf8_decode(c)},_utf8_encode:function(r){r=r.replace(/\r\n/g,"\n");for(var t="",e=0;e<r.length;e++){var o=r.charCodeAt(e);o<128?t+=String.fromCharCode(o):o>127&&o<2048?(t+=String.fromCharCode(o>>6|192),t+=String.fromCharCode(63&o|128)):(t+=String.fromCharCode(o>>12|224),t+=String.fromCharCode(o>>6&63|128),t+=String.fromCharCode(63&o|128))}return t},_utf8_decode:function(r){for(var t="",e=0,o=c1=c2=0;e<r.length;)(o=r.charCodeAt(e))<128?(t+=String.fromCharCode(o),e++):o>191&&o<224?(c2=r.charCodeAt(e+1),t+=String.fromCharCode((31&o)<<6|63&c2),e+=2):(c2=r.charCodeAt(e+1),c3=r.charCodeAt(e+2),t+=String.fromCharCode((15&o)<<12|(63&c2)<<6|63&c3),e+=3);return t}};
jQuery(function($){
  // http://stackoverflow.com/questions/24816/escaping-html-strings-with-jquery
  var entityMap={"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;","/":"&#x2F;","`":"&#x60;","=":"&#x3D;"};
  function jq(myid) {return "#" + myid.replace( /(:|\.|\[|\]|,|=|@)/g, "\\$1" );}
  function escapeHtml(n){return String(n).replace(/[&<>"'`=\/]/g,function(n){return entityMap[n]})}
  function validateRegex(e){var t=e.split("/"),n=e,r="";t.length>1&&(n=t[1],r=t[2]);try{return new RegExp(n,r),!0}catch(e){return!1}}
  function humanFileSize(i){if(Math.abs(i)<1024)return i+" B";var B=["KiB","MiB","GiB","TiB","PiB","EiB","ZiB","YiB"],e=-1;do{i/=1024,++e}while(Math.abs(i)>=1024&&e<B.length-1);return i.toFixed(1)+" "+B[e]}
  function hashCode(t){for(var n=0,r=0;r<t.length;r++)n=t.charCodeAt(r)+((n<<5)-n);return n}
  function intToRGB(t){var n=(16777215&t).toString(16).toUpperCase();return"00000".substring(0,6-n.length)+n}
  $("#dkim_missing_keys").on('click', function(e) {
    e.preventDefault();
     var domains = [];
     $('.dkim_missing').each(function() {
       domains.push($(this).val());
     });
     $('#dkim_add_domains').val(domains);
  });
  $(".arrow-toggle").on('click', function(e) { e.preventDefault(); $(this).find('.arrow').toggleClass("animation"); });
  $("#mass_exclude").change(function(){ $("#mass_include").selectpicker('deselectAll'); });
  $("#mass_include").change(function(){ $("#mass_exclude").selectpicker('deselectAll'); });
  $("#mass_disarm").click(function() { $("#mass_send").attr("disabled", !this.checked); });
  $(".admin-ays-dialog").click(function() { return confirm(lang.ays); });
  $(".validate_rspamd_regex").click(function( event ) {
    event.preventDefault();
    var regex_map_id = $(this).data('regex-map');
    var regex_data = $(jq(regex_map_id)).val().split(/\r?\n/);
    var regex_valid = true;
    for(var i = 0;i < regex_data.length;i++){
      if(regex_data[i].startsWith('#') || !regex_data[i]){
        continue;
      }
      if(!validateRegex(regex_data[i])) {
        mailcow_alert_box('Cannot build regex from line ' + (i+1), 'danger');
        var regex_valid = false;
        break;
      }
      if(!regex_data[i].startsWith('/') || !/\/[ims]?$/.test(regex_data[i])){
        mailcow_alert_box('Line ' + (i+1) + ' is invalid', 'danger');
        var regex_valid = false;
        break;
      }
    }
    if (regex_valid) {
      mailcow_alert_box('Regex OK', 'success');
      $('button[data-id="' + regex_map_id + '"]').attr({"disabled": false});
    }
  });
  $('.textarea-code').on('keyup', function() {
    $('.submit_rspamd_regex').attr({"disabled": true});
  });
  $("#show_rspamd_global_filters").click(function() {
    $.get("/inc/ajax/show_rspamd_global_filters.php");
    $("#confirm_show_rspamd_global_filters").hide();
    $("#rspamd_global_filters").removeClass("d-none");
    localStorage.setItem('rspamd_global_filters_confirmed', 'true');
  });
  
  $(document).ready(function() {
    if (localStorage.getItem('rspamd_global_filters_confirmed') === 'true') {
      $("#confirm_show_rspamd_global_filters").hide();
      $("#rspamd_global_filters").removeClass("d-none");
    }
  });
  
  $("#super_delete").click(function() { return confirm(lang.queue_ays); });

  $(".refresh_table").on('click', function(e) {
    e.preventDefault();
    var table_name = $(this).data('table');
    $('#' + table_name).DataTable().ajax.reload();
  });
  function draw_domain_admins() {
    // just recalc width if instance already exists
    if ($.fn.DataTable.isDataTable('#domainadminstable') ) {
      $('#domainadminstable').DataTable().columns.adjust().responsive.recalc();
      return;
    }

    $('#domainadminstable').DataTable({
      responsive: true,
      processing: true,
      serverSide: false,
      stateSave: true,
      pageLength: pagination_size,
      dom: "<'row'<'col-sm-12 col-md-6'f><'col-sm-12 col-md-6'l>>" +
           "tr" +
           "<'row'<'col-sm-12 col-md-5'i><'col-sm-12 col-md-7'p>>",
      language: lang_datatables,
      ajax: {
        type: "GET",
        url: "/api/v1/get/domain-admin/all",
        dataSrc: function(data){
          return process_table_data(data, 'domainadminstable');
        }
      },
      columns: [
        {
          // placeholder, so checkbox will not block child row toggle
          title: '',
          data: null,
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: '',
          data: 'chkbox',
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: lang.username,
          data: 'username',
          defaultContent: ''
        },
        {
          title: lang.admin_domains,
          data: 'selected_domains',
          defaultContent: '',
        },
        {
          title: "TFA",
          data: 'tfa_active',
          defaultContent: '',
            render: function (data, type) {
            if(data == 1) return '<i class="bi bi-check-lg"><span class="sorting-value">1</span></i>';
            else return '<i class="bi bi-x-lg"><span class="sorting-value">0</span></i>';
          }
        },
        {
          title: lang.active,
          data: 'active',
          defaultContent: '',
          render: function (data, type) {
            if(data == 1) return '<i class="bi bi-check-lg"><span class="sorting-value">1</span></i>';
            else return '<i class="bi bi-x-lg"><span class="sorting-value">0</span></i>';
          }
        },
        {
          title: lang.action,
          data: 'action',
          className: 'dt-sm-head-hidden dt-text-right',
          defaultContent: ''
        },
      ],
      initComplete: function(settings, json){
      }
    });
  }
  function draw_oauth2_clients() {
    // just recalc width if instance already exists
    if ($.fn.DataTable.isDataTable('#oauth2clientstable') ) {
      $('#oauth2clientstable').DataTable().columns.adjust().responsive.recalc();
      return;
    }

    $('#oauth2clientstable').DataTable({
      responsive: true,
      processing: true,
      serverSide: false,
      stateSave: true,
      pageLength: pagination_size,
      dom: "<'row'<'col-sm-12 col-md-6'f><'col-sm-12 col-md-6'l>>" +
           "tr" +
           "<'row'<'col-sm-12 col-md-5'i><'col-sm-12 col-md-7'p>>",
      language: lang_datatables,
      ajax: {
        type: "GET",
        url: "/api/v1/get/oauth2-client/all",
        dataSrc: function(data){
          return process_table_data(data, 'oauth2clientstable');
        }
      },
      columns: [
        {
          // placeholder, so checkbox will not block child row toggle
          title: '',
          data: null,
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: '',
          data: 'chkbox',
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: 'ID',
          data: 'id',
          defaultContent: ''
        },
        {
          title: lang.oauth2_client_id,
          data: 'client_id',
          defaultContent: ''
        },
        {
          title: lang.oauth2_client_secret,
          data: 'client_secret',
          defaultContent: ''
        },
        {
          title: lang.oauth2_redirect_uri,
          data: 'redirect_uri',
          defaultContent: ''
        },
        {
          title: lang.action,
          data: 'action',
          className: 'dt-sm-head-hidden dt-text-right',
          defaultContent: ''
        },
      ]
    });
  }
  function draw_api_keys() {
    // just recalc width if instance already exists
    if ($.fn.DataTable.isDataTable('#apikeystable') ) {
      $('#apikeystable').DataTable().columns.adjust().responsive.recalc();
      return;
    }

    $('#apikeystable').DataTable({
      responsive: true,
      processing: true,
      serverSide: false,
      stateSave: true,
      pageLength: pagination_size,
      dom: "<'row'<'col-sm-12 col-md-6'f><'col-sm-12 col-md-6'l>>" +
           "tr" +
           "<'row'<'col-sm-12 col-md-5'i><'col-sm-12 col-md-7'p>>",
      language: lang_datatables,
      ajax: {
        type: "GET",
        url: "/api/v1/get/api-key/all",
        dataSrc: function(data){
          return process_table_data(data, 'apikeystable');
        }
      },
      createdRow: function(row, data) {
        // service keys from mailcow.conf are read-only
        if (data.service == 1) $(row).addClass('opacity-75');
      },
      columns: [
        {
          // placeholder, so checkbox will not block child row toggle
          title: '',
          data: null,
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: '',
          data: 'chkbox',
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: 'ID',
          data: 'id',
          defaultContent: ''
        },
        {
          title: lang.description,
          data: 'desc',
          defaultContent: ''
        },
        {
          title: lang.access,
          data: 'access_type',
          defaultContent: ''
        },
        {
          title: lang.api_key,
          data: 'key',
          defaultContent: ''
        },
        {
          title: lang.api_networks,
          data: 'networks',
          defaultContent: ''
        },
        {
          title: lang.active,
          data: 'active',
          defaultContent: '',
          render: function (data, type) {
            if(data == 1) return '<i class="bi bi-check-lg"><span class="sorting-value">1</span></i>';
            else return '<i class="bi bi-x-lg"><span class="sorting-value">0</span></i>';
          }
        },
        {
          title: lang.action,
          data: 'action',
          className: 'dt-sm-head-hidden dt-text-right',
          defaultContent: ''
        },
      ]
    });
  }
  function draw_scim_tokens() {
    // just recalc width if instance already exists
    if ($.fn.DataTable.isDataTable('#scimtokenstable') ) {
      $('#scimtokenstable').DataTable().columns.adjust().responsive.recalc();
      return;
    }

    $('#scimtokenstable').DataTable({
      responsive: true,
      processing: true,
      serverSide: false,
      stateSave: true,
      pageLength: pagination_size,
      dom: "<'row'<'col-sm-12 col-md-6'f><'col-sm-12 col-md-6'l>>" +
           "tr" +
           "<'row'<'col-sm-12 col-md-5'i><'col-sm-12 col-md-7'p>>",
      language: lang_datatables,
      ajax: {
        type: "GET",
        url: "/api/v1/get/scim-token/all",
        dataSrc: function(data){
          return process_table_data(data, 'scimtokenstable');
        }
      },
      columns: [
        { title: '', data: null, searchable: false, orderable: false, defaultContent: '' },
        { title: '', data: 'chkbox', searchable: false, orderable: false, defaultContent: '' },
        { title: 'ID', data: 'id', defaultContent: '' },
        { title: lang.description, data: 'desc', defaultContent: '' },
        { title: lang.scim_domain_restriction, data: 'restriction', defaultContent: '' },
        { title: lang.scim_group_domain, data: 'groups', defaultContent: '' },
        { title: lang.iam_default_template, data: 'template', defaultContent: '' },
        { title: lang.api_networks, data: 'networks', defaultContent: '' },
        {
          title: lang.active,
          data: 'active',
          defaultContent: '',
          render: function (data, type) {
            if(data == 1) return '<i class="bi bi-check-lg"><span class="sorting-value">1</span></i>';
            else return '<i class="bi bi-x-lg"><span class="sorting-value">0</span></i>';
          }
        },
        { title: lang.action, data: 'action', className: 'dt-sm-head-hidden dt-text-right', defaultContent: '' },
      ]
    });
  }
  function draw_admins() {
    // just recalc width if instance already exists
    if ($.fn.DataTable.isDataTable('#adminstable') ) {
      $('#adminstable').DataTable().columns.adjust().responsive.recalc();
      return;
    }

    $('#adminstable').DataTable({
      responsive: true,
      processing: true,
      serverSide: false,
      stateSave: true,
      pageLength: pagination_size,
      dom: "<'row'<'col-sm-12 col-md-6'f><'col-sm-12 col-md-6'l>>" +
           "tr" +
           "<'row'<'col-sm-12 col-md-5'i><'col-sm-12 col-md-7'p>>",
      language: lang_datatables,
      ajax: {
        type: "GET",
        url: "/api/v1/get/admin/all",
        dataSrc: function(data){
          return process_table_data(data, 'adminstable');
        }
      },
      columns: [
        {
          // placeholder, so checkbox will not block child row toggle
          title: '',
          data: null,
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: '',
          data: 'chkbox',
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: lang.username,
          data: 'username',
          defaultContent: ''
        },
        {
          title: "TFA",
          data: 'tfa_active',
          defaultContent: '',
          render: function (data, type) {
            if(data == 1) return '<i class="bi bi-check-lg"><span class="sorting-value">1</span></i>';
            else return '<i class="bi bi-x-lg"><span class="sorting-value">0</span></i>';
          }
        },
        {
          title: lang.active,
          data: 'active',
          defaultContent: '',
          render: function (data, type) {
            if(data == 1) return '<i class="bi bi-check-lg"><span class="sorting-value">1</span></i>';
            else return '<i class="bi bi-x-lg"><span class="sorting-value">0</span></i>';
          }
        },
        {
          title: lang.action,
          data: 'action',
          defaultContent: '',
          className: 'dt-sm-head-hidden dt-text-right'
        },
      ]
    });
  }
  function draw_fwd_hosts() {
    // just recalc width if instance already exists
    if ($.fn.DataTable.isDataTable('#forwardinghoststable') ) {
      $('#forwardinghoststable').DataTable().columns.adjust().responsive.recalc();
      return;
    }

    $('#forwardinghoststable').DataTable({
      responsive: true,
      processing: true,
      serverSide: false,
      stateSave: true,
      pageLength: pagination_size,
      dom: "<'row'<'col-sm-12 col-md-6'f><'col-sm-12 col-md-6'l>>" +
           "tr" +
           "<'row'<'col-sm-12 col-md-5'i><'col-sm-12 col-md-7'p>>",
      language: lang_datatables,
      ajax: {
        type: "GET",
        url: "/api/v1/get/fwdhost/all",
        dataSrc: function(data){
          return process_table_data(data, 'forwardinghoststable');
        }
      },
      columns: [
        {
          // placeholder, so checkbox will not block child row toggle
          title: '',
          data: null,
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: '',
          data: 'chkbox',
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: lang.host,
          data: 'host',
          defaultContent: ''
        },
        {
          title: lang.source,
          data: 'source',
          defaultContent: ''
        },
        {
          title: lang.spamfilter,
          data: 'keep_spam',
          defaultContent: '',
          render: function(data, type){
            return 'yes'==data?'<i class="bi bi-x-lg"><span class="sorting-value">yes</span></i>':'no'==data&&'<i class="bi bi-check-lg"><span class="sorting-value">no</span></i>';
          }
        },
        {
          title: lang.action,
          data: 'action',
          className: 'dt-sm-head-hidden dt-text-right',
          defaultContent: ''
        },
      ]
    });
  }
  function draw_relayhosts() {
    // just recalc width if instance already exists
    if ($.fn.DataTable.isDataTable('#relayhoststable') ) {
      $('#relayhoststable').DataTable().columns.adjust().responsive.recalc();
      return;
    }

    $('#relayhoststable').DataTable({
      responsive: true,
      processing: true,
      serverSide: false,
      stateSave: true,
      pageLength: pagination_size,
      dom: "<'row'<'col-sm-12 col-md-6'f><'col-sm-12 col-md-6'l>>" +
           "tr" +
           "<'row'<'col-sm-12 col-md-5'i><'col-sm-12 col-md-7'p>>",
      language: lang_datatables,
      ajax: {
        type: "GET",
        url: "/api/v1/get/relayhost/all",
        dataSrc: function(data){
          return process_table_data(data, 'relayhoststable');
        }
      },
      columns: [
        {
          // placeholder, so checkbox will not block child row toggle
          title: '',
          data: null,
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: '',
          data: 'chkbox',
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: 'ID',
          data: 'id',
          defaultContent: ''
        },
        {
          title: lang.host,
          data: 'hostname',
          defaultContent: '',
          render: function (data, type) {
            return escapeHtml(data);
          }
        },
        {
          title: lang.username,
          data: 'username',
          defaultContent: ''
        },
        {
          title: lang.in_use_by,
          data: 'in_use_by',
          defaultContent: ''
        },
        {
          title: lang.active,
          data: 'active',
          defaultContent: '',
          render: function (data, type) {
            if(data == 1) return '<i class="bi bi-check-lg"><span class="sorting-value">1</span></i>';
            else return '<i class="bi bi-x-lg"><span class="sorting-value">0</span></i>';
          }
        },
        {
          title: lang.action,
          data: 'action',
          className: 'dt-sm-head-hidden dt-text-right',
          defaultContent: ''
        },
      ]
    });
  }
  function draw_transport_maps() {
    // just recalc width if instance already exists
    if ($.fn.DataTable.isDataTable('#transportstable') ) {
      $('#transportstable').DataTable().columns.adjust().responsive.recalc();
      return;
    }

    $('#transportstable').DataTable({
      responsive: true,
      processing: true,
      serverSide: false,
      stateSave: true,
      pageLength: pagination_size,
      dom: "<'row'<'col-sm-12 col-md-6'f><'col-sm-12 col-md-6'l>>" +
           "tr" +
           "<'row'<'col-sm-12 col-md-5'i><'col-sm-12 col-md-7'p>>",
      language: lang_datatables,
      ajax: {
        type: "GET",
        url: "/api/v1/get/transport/all",
        dataSrc: function(data){
          return process_table_data(data, 'transportstable');
        }
      },
      columns: [
        {
          // placeholder, so checkbox will not block child row toggle
          title: '',
          data: null,
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: '',
          data: 'chkbox',
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: 'ID',
          data: 'id',
          defaultContent: ''
        },
        {
          title: lang.destination,
          data: 'destination',
          defaultContent: ''
        },
        {
          title: lang.nexthop,
          data: 'nexthop',
          defaultContent: ''
        },
        {
          title: lang.username,
          data: 'username',
          defaultContent: ''
        },
        {
          title: lang.active,
          data: 'active',
          defaultContent: '',
          render: function (data, type) {
            if(data == 1) return '<i class="bi bi-check-lg"><span class="sorting-value">1</span></i>';
            else return '<i class="bi bi-x-lg"><span class="sorting-value">0</span></i>';
          }
        },
        {
          title: lang.action,
          data: 'action',
          className: 'dt-sm-head-hidden dt-text-right',
          defaultContent: ''
        },
      ]
    });
  }

  function process_table_data(data, table) {
    if (table == 'relayhoststable') {
      $.each(data, function (i, item) {
        item.action = '<div class="btn-group">' +
          '<a href="#" data-bs-toggle="modal" data-bs-target="#testTransportModal" data-transport-id="' + encodeURI(item.id) + '" data-transport-type="sender-dependent" class="btn btn-xs btn-xs-lg btn-xs-third btn-secondary"><i class="bi bi-caret-right-fill"></i> Test</a>' +
          '<a href="/edit/relayhost/' + encodeURI(item.id) + '" class="btn btn-xs btn-xs-lg btn-xs-third btn-secondary"><i class="bi bi-pencil-fill"></i> ' + lang.edit + '</a>' +
          '<a href="#" data-action="delete_selected" data-id="single-rlyhost" data-api-url="delete/relayhost" data-item="' + encodeURI(item.id) + '" class="btn btn-xs btn-xs-lg btn-xs-third btn-danger"><i class="bi bi-trash"></i> ' + lang.remove + '</a>' +
          '</div>';
        if (item.used_by_mailboxes == '') { item.in_use_by = item.used_by_domains; }
        else if (item.used_by_domains == '') { item.in_use_by = item.used_by_mailboxes; }
        else { item.in_use_by = item.used_by_mailboxes + '<hr style="margin:5px 0px 5px 0px;">' + item.used_by_domains; }
        item.chkbox = '<input type="checkbox" class="form-check-input" data-id="rlyhosts" name="multi_select" value="' + item.id + '" />';
      });
    } else if (table == 'transportstable') {
      $.each(data, function (i, item) {
        if (item.is_mx_based) {
          item.destination = '<i class="bi bi-info-circle-fill text-info mx-info" data-bs-toggle="tooltip" title="' + lang.is_mx_based + '"></i> <code>' + item.destination + '</code>';
        }
        if (item.username) {
          item.username = '<i style="color:#' + intToRGB(hashCode(item.nexthop)) + ';" class="bi bi-square-fill"></i> ' + item.username;
        }
        item.action = '<div class="btn-group">' +
          '<a href="#" data-bs-toggle="modal" data-bs-target="#testTransportModal" data-transport-id="' + encodeURI(item.id) + '" data-transport-type="transport-map" class="btn btn-xs btn-xs-lg btn-xs-third btn-secondary"><i class="bi bi-caret-right-fill"></i> Test</a>' +
          '<a href="/edit/transport/' + encodeURI(item.id) + '" class="btn btn-xs btn-xs-lg btn-xs-third btn-secondary"><i class="bi bi-pencil-fill"></i> ' + lang.edit + '</a>' +
          '<a href="#" data-action="delete_selected" data-id="single-transport" data-api-url="delete/transport" data-item="' + encodeURI(item.id) + '" class="btn btn-xs btn-xs-lg btn-xs-third btn-danger"><i class="bi bi-trash"></i> ' + lang.remove + '</a>' +
          '</div>';
        item.chkbox = '<input type="checkbox" class="form-check-input" data-id="transports" name="multi_select" value="' + item.id + '" />';
      });
    } else if (table == 'queuetable') {
      $.each(data, function (i, item) {
        item.chkbox = '<input type="checkbox" class="form-check-input" data-id="mailqitems" name="multi_select" value="' + item.queue_id + '" />';
        rcpts = $.map(item.recipients, function(i) {
          return escapeHtml(i);
        });
        item.recipients = rcpts.join('<hr style="margin:1px!important">');
        item.action = '<div class="btn-group">' +
          '<a href="#" data-bs-toggle="modal" data-bs-target="#showQueuedMsg" data-queue-id="' + encodeURI(item.queue_id) + '" class="btn btn-xs btn-xs-lg btn-secondary">' + lang.queue_show_message + '</a>' +
          '</div>';
      });
    } else if (table == 'forwardinghoststable') {
      $.each(data, function (i, item) {
        item.action = '<div class="btn-group">' +
          '<a href="#" data-action="delete_selected" data-id="single-fwdhost" data-api-url="delete/fwdhost" data-item="' + encodeURI(item.host) + '" class="btn btn-xs btn-xs-lg btn-danger"><i class="bi bi-trash"></i> ' + lang.remove + '</a>' +
          '</div>';
        item.chkbox = '<input type="checkbox" class="form-check-input" data-id="fwdhosts" name="multi_select" value="' + item.host + '" />';
      });
    } else if (table == 'oauth2clientstable') {
      $.each(data, function (i, item) {
        item.action = '<div class="btn-group">' +
          '<a href="/edit/oauth2client/' + encodeURI(item.id) + '" class="btn btn-xs btn-xs-lg btn-xs-half btn-secondary"><i class="bi bi-pencil-fill"></i> ' + lang.edit + '</a>' +
          '<a href="#" data-action="delete_selected" data-id="single-oauth2-client" data-api-url="delete/oauth2-client" data-item="' + encodeURI(item.id) + '" class="btn btn-xs btn-xs-lg btn-xs-half btn-danger"><i class="bi bi-trash"></i> ' + lang.remove + '</a>' +
          '</div>';
        item.scope = "profile";
        item.grant_types = 'refresh_token password authorization_code';
        item.chkbox = '<input type="checkbox" class="form-check-input" data-id="oauth2_clients" name="multi_select" value="' + item.id + '" />';
      });
    } else if (table == 'apikeystable') {
      $.each(data, function (i, item) {
        item.desc = escapeHtml(item.description);
        item.access_type = (item.access == 'rw') ?
          '<span class="badge bg-warning text-dark">' + lang.api_read_write + '</span>' :
          '<span class="badge bg-info">' + lang.api_read_only + '</span>';
        item.key = '<code>' + escapeHtml(item.api_key) + '</code> ' +
          '<a href="#" class="api-key-copy" data-key="' + escapeHtml(item.api_key) + '" title="' + lang.copy_to_clipboard + '"><i class="bi bi-clipboard"></i></a>';
        if (item.skip_ip_check == 1) {
          item.networks = '<span class="text-muted">' + lang.api_skip_ip_check + '</span>';
        } else {
          item.networks = $.map(item.allow_from, function(n) { return escapeHtml(n); }).join('<br>');
        }
        if (item.service == 1) {
          // service keys are shown, but cannot be changed here
          item.desc = '<i class="bi bi-lock-fill" title="' + lang.api_service_key + '"></i> ' + item.desc +
            ' <span class="badge bg-secondary">mailcow.conf</span>';
          item.chkbox = '<input type="checkbox" class="form-check-input" disabled />';
          item.action = '<div class="btn-group">' +
            '<a class="btn btn-xs btn-xs-lg btn-xs-half btn-secondary disabled" aria-disabled="true"><i class="bi bi-pencil-fill"></i> ' + lang.edit + '</a>' +
            '<a class="btn btn-xs btn-xs-lg btn-xs-half btn-danger disabled" aria-disabled="true"><i class="bi bi-trash"></i> ' + lang.remove + '</a>' +
            '</div>';
        } else {
          item.chkbox = '<input type="checkbox" class="form-check-input" data-id="api_keys" name="multi_select" value="' + item.id + '" />';
          item.action = '<div class="btn-group">' +
            '<a href="/edit/api-key/' + encodeURI(item.id) + '" class="btn btn-xs btn-xs-lg btn-xs-half btn-secondary"><i class="bi bi-pencil-fill"></i> ' + lang.edit + '</a>' +
            '<a href="#" data-action="delete_selected" data-id="single-api-key" data-api-url="delete/api-key" data-item="' + encodeURI(item.id) + '" class="btn btn-xs btn-xs-lg btn-xs-half btn-danger"><i class="bi bi-trash"></i> ' + lang.remove + '</a>' +
            '</div>';
        }
      });
    } else if (table == 'scimtokenstable') {
      $.each(data, function (i, item) {
        item.desc = escapeHtml(item.description);
        item.restriction = item.domain_restriction ? escapeHtml(item.domain_restriction) : lang.scim_all_domains;
        item.groups = escapeHtml(item.domain_restriction || item.group_domain || '-');
        item.template = escapeHtml(item.default_template || '-');
        item.networks = item.allow_from.length ? $.map(item.allow_from, function(n) { return escapeHtml(n); }).join('<br>') : '-';
        item.chkbox = '<input type="checkbox" class="form-check-input" data-id="scim_tokens" name="multi_select" value="' + item.id + '" />';
        item.action = '<div class="btn-group">' +
          '<a href="/edit/scim-token/' + encodeURI(item.id) + '" class="btn btn-xs btn-xs-lg btn-xs-half btn-secondary"><i class="bi bi-pencil-fill"></i> ' + lang.edit + '</a>' +
          '<a href="#" data-action="delete_selected" data-id="single-scim-token" data-api-url="delete/scim-token" data-item="' + encodeURI(item.id) + '" class="btn btn-xs btn-xs-lg btn-xs-half btn-danger"><i class="bi bi-trash"></i> ' + lang.remove + '</a>' +
          '</div>';
      });
    } else if (table == 'domainadminstable') {
      $.each(data, function (i, item) {
        item.selected_domains = escapeHtml(item.selected_domains);
        item.selected_domains = item.selected_domains.toString().replace(/,/g, "<br>");
        item.chkbox = '<input type="checkbox" class="form-check-input" data-id="domain_admins" name="multi_select" value="' + item.username + '" />';
        item.action = '<div class="btn-group">' +
          '<a href="/edit/domainadmin/' + encodeURI(item.username) + '" class="btn btn-xs btn-xs-lg btn-xs-third btn-secondary"><i class="bi bi-pencil-fill"></i> ' + lang.edit + '</a>' +
          '<a href="#" data-action="delete_selected" data-id="single-domain-admin" data-api-url="delete/domain-admin" data-item="' + encodeURI(item.username) + '" class="btn btn-xs btn-xs-lg btn-xs-third btn-danger"><i class="bi bi-trash"></i> ' + lang.remove + '</a>' +
          '<a href="/domainadmin/?duallogin=' + encodeURIComponent(item.username) + '" class="btn btn-xs btn-xs-lg btn-xs-third btn-success"><i class="bi bi-person-fill"></i> Login</a>' +
          '</div>';
      });
    } else if (table == 'adminstable') {
      $.each(data, function (i, item) {
        if (admin_username.toLowerCase() == item.username.toLowerCase()) {
          item.usr = '<i class="bi bi-person-check"></i> ' + item.username;
        } else {
          item.usr = item.username;
        }
        item.chkbox = '<input type="checkbox" class="form-check-input" data-id="admins" name="multi_select" value="' + item.username + '" />';
        item.action = '<div class="btn-group">' +
          '<a href="/edit/admin/' + encodeURI(item.username) + '" class="btn btn-xs btn-xs-lg btn-xs-half btn-secondary"><i class="bi bi-pencil-fill"></i> ' + lang.edit + '</a>' +
          '<a href="#" data-action="delete_selected" data-id="single-admin" data-api-url="delete/admin" data-item="' + encodeURI(item.username) + '" class="btn btn-xs btn-xs-lg btn-xs-half btn-danger"><i class="bi bi-trash"></i> ' + lang.remove + '</a>' +
          '</div>';
      });
    }
    return data
  };

  // detect element visibility changes
  function onVisible(element, callback) {
    $(document).ready(function() {
      element_object = document.querySelector(element);
      if (element_object === null) return;

      new IntersectionObserver((entries, observer) => {
        entries.forEach(entry => {
          if(entry.intersectionRatio > 0) {
            callback(element_object);
          }
        });
      }).observe(element_object);
    });
  }
  // Draw Table if tab is active
  onVisible("[id^=adminstable]", () => draw_admins());
  onVisible("[id^=domainadminstable]", () => draw_domain_admins());
  onVisible("[id^=oauth2clientstable]", () => draw_oauth2_clients());
  onVisible("[id^=apikeystable]", () => draw_api_keys());
  onVisible("[id^=scimtokenstable]", () => draw_scim_tokens());
  onVisible("[id^=forwardinghoststable]", () => draw_fwd_hosts());
  onVisible("[id^=relayhoststable]", () => draw_relayhosts());
  onVisible("[id^=transportstable]", () => draw_transport_maps());


  $('body').on('click', 'span.footable-toggle', function () {
    event.stopPropagation();
  })

  // API key: no allowed networks without IP check
  $(".api-skip-ip-check").change(function() {
    $($(this).data('target')).prop('disabled', this.checked);
  });
  $(document).on('click', '.api-key-copy', function(e) {
    e.preventDefault();
    navigator.clipboard.writeText($(this).attr('data-key'));
    mailcow_alert_box(lang.copy_to_clipboard, 'success');
  });
  // Relayhost
  $('#testRelayhostModal').on('show.bs.modal', function (e) {
    $('#test_relayhost_result').text("-");
    button = $(e.relatedTarget)
    if (button != null) {
      $('#relayhost_id').val(button.data('relayhost-id'));
    }
  })
  $('#test_relayhost').on('click', function (e) {
    e.preventDefault();
    prev = $('#test_relayhost').text();
    $(this).prop("disabled",true);
    $(this).html('<i class="bi bi-arrow-repeat icon-spin"></i> ');
    $.ajax({
      type: 'GET',
      url: '/inc/ajax/relay_check.php',
      dataType: 'text',
      data: $('#test_relayhost_form').serialize(),
      complete: function (data) {
        $('#test_relayhost_result').html(data.responseText);
        $('#test_relayhost').prop("disabled",false);
        $('#test_relayhost').text(prev);
      }
    });
  })
  // Transport
  $('#testTransportModal').on('show.bs.modal', function (e) {
    $('#test_transport_result').text("-");
    button = $(e.relatedTarget)
    if (button != null) {
      $('#transport_id').val(button.data('transport-id'));
      $('#transport_type').val(button.data('transport-type'));
    }
  })
  $('#test_transport').on('click', function (e) {
    e.preventDefault();
    prev = $('#test_transport').text();
    $(this).prop("disabled",true);
    $(this).html('<div class="spinner-border" role="status"><span class="visually-hidden">Loading...</span></div> ');
    $.ajax({
      type: 'GET',
      url: '/inc/ajax/transport_check.php',
      dataType: 'text',
      data: $('#test_transport_form').serialize(),
      complete: function (data) {
        $('#test_transport_result').html(data.responseText);
        $('#test_transport').prop("disabled",false);
        $('#test_transport').text(prev);
      }
    });
  })
  // DKIM private key modal
  $('#showDKIMprivKey').on('show.bs.modal', function (e) {
    $('#priv_key_pre').text("-");
    p_related = $(e.relatedTarget)
    if (p_related != null) {
      var decoded_key = Base64.decode((p_related.data('priv-key')));
      $('#priv_key_pre').text(decoded_key);
    }
  })
  // FIDO2 friendly name modal
  $('#fido2ChangeFn').on('show.bs.modal', function (e) {
    rename_link = $(e.relatedTarget)
    if (rename_link != null) {
      $('#fido2_cid').val(rename_link.data('cid'));
      $('#fido2_subject_desc').text(Base64.decode(rename_link.data('subject')));
    }
  })
  // App links
  // setup eventlistener
  setAppHideEvent();
  function setAppHideEvent(){
    $('.app_hide').off('change');
    $('.app_hide').on('change', function (e) {
      var value = $(this).is(':checked') ? '1' : '0';
      $(this).parent().children(':first-child').val(value);
    })
  }
  function add_table_row(table_id, type) {
    var row = $('<tr />');
    if (type == "app_link") {
      cols = '<td><input class="input-sm input-xs-lg form-control" data-id="app_links" type="text" name="app" required></td>';
      cols += '<td><input class="input-sm input-xs-lg form-control" data-id="app_links" type="text" name="href" required></td>';
      cols += '<td><input class="input-sm input-xs-lg form-control" data-id="app_links" type="text" name="user_href" required></td>';
      cols += '<td><div class="d-flex align-items-center justify-content-center" style="height: 33.5px"><input data-id="app_links" type="hidden" name="hide" value="0"><input class="form-check-input app_hide" type="checkbox" value="1"></div></td>';
      cols += '<td><a href="#" role="button" class="btn btn-sm btn-xs-lg btn-secondary h-100 w-100" type="button">' + lang.remove_row + '</a></td>';
    } else if (type == "f2b_regex") {
      cols = '<td><input style="text-align:center" class="input-sm input-xs-lg form-control" data-id="f2b_regex" type="text" value="+" disabled></td>';
      cols += '<td><input class="input-sm input-xs-lg form-control regex-input" data-id="f2b_regex" type="text" name="regex" required></td>';
      cols += '<td><a href="#" role="button" class="btn btn-sm btn-xs-lg btn-secondary h-100 w-100" type="button">' + lang.remove_row + '</a></td>';
    }

    row.append(cols);
    table_id.append(row);
    if (type == "app_link")
      setAppHideEvent();
  }
  $('#app_link_table').on('click', 'tr a', function (e) {
    e.preventDefault();
    $(this).parents('tr').remove();
  });
  $('#f2b_regex_table').on('click', 'tr a', function (e) {
    e.preventDefault();
    $(this).parents('tr').remove();
  });
  $('#add_app_link_row').click(function() {
    add_table_row($('#app_link_table'), "app_link");
  });
  $('#add_f2b_regex_row').click(function() {
    add_table_row($('#f2b_regex_table'), "f2b_regex");
  });
  // IAM test connection
  $('.iam_test_connection').click(async function(e){
    e.preventDefault();
    var data = { attr: $('form[data-id="' + $(this).data('id') + '"]').serializeObject() };
    var res = await fetch("/api/v1/edit/identity-provider-test", {
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrf_token,
      },
      method:'POST',
      cache:'no-cache',
      body: JSON.stringify(data)
    });
    res = await res.json();
    if (res.type === 'success'){
      return mailcow_alert_box(lang_success.iam_test_connection, 'success');
    }
    return mailcow_alert_box(lang_danger.iam_test_connection, 'danger');
  });

  $('.iam_rolemap_add_keycloak').click(async function(e){
    addAttributeMappingRow('#iam_keycloak_mapping_list', '.iam_keycloak_rolemap_del', e);
  });
  $('.iam_rolemap_add_generic').click(async function(e){
    addAttributeMappingRow('#iam_generic_mapping_list', '.iam_generic_rolemap_del', e);
  });
  $('.iam_rolemap_add_ldap').click(async function(e){
    addAttributeMappingRow('#iam_ldap_mapping_list', '.iam_ldap_rolemap_del', e);
  });
  $('.iam_rolemap_add_scim').click(async function(e){
    addAttributeMappingRow('#iam_scim_mapping_list', '.iam_scim_rolemap_del', e);
  });
  $('.iam_scim_rolemap_del').click(async function(e){
    deleteAttributeMappingRow(this, e);
  });
  $('.iam_keycloak_rolemap_del').click(async function(e){
    deleteAttributeMappingRow(this, e);
  });
  $('.iam_generic_rolemap_del').click(async function(e){
    deleteAttributeMappingRow(this, e);
  });
  $('.iam_ldap_rolemap_del').click(async function(e){
    deleteAttributeMappingRow(this, e);
  });
  $('.iam_redirect_add_keycloak').click(async function(e){
    addRedirectUrlRow('#iam_keycloak_redirect_list', '.iam_keycloak_redirect_del', e);
  });
  $('.iam_redirect_add_generic').click(async function(e){
    addRedirectUrlRow('#iam_generic_redirect_list', '.iam_generic_redirect_del', e);
  });
  $('.iam_keycloak_redirect_del').click(async function(e){
    deleteRedirectUrlRow(this, e);
  });
  $('.iam_generic_redirect_del').click(async function(e){
    deleteRedirectUrlRow(this, e);
  });
  // selecting identity provider
  $('#iam_provider').on('change', function(){
    // toggle password fields
    if (this.value === 'keycloak'){
      $('#keycloak_settings').removeClass('d-none');
      $('#generic_oidc_settings').addClass('d-none');
      $('#ldap_settings').addClass('d-none');
    } else if (this.value === 'generic-oidc') {
      $('#generic_oidc_settings').removeClass('d-none');
      $('#keycloak_settings').addClass('d-none');
      $('#ldap_settings').addClass('d-none');
    } else if (this.value === 'ldap') {
      $('#ldap_settings').removeClass('d-none');
      $('#generic_oidc_settings').addClass('d-none');
      $('#keycloak_settings').addClass('d-none');
    }
  });
  // LDAP: one select for the excluding use_ssl and use_tls (select only, bootstrap-select copies the class to its wrapper)
  $('select.iam_ldap_encryption').on('change', function() {
    var $form = $(this).closest('form');
    $form.find('input[name="use_ssl"]').val(this.value === 'ssl' ? 1 : 0);
    $form.find('input[name="use_tls"]').val(this.value === 'tls' ? 1 : 0);
  });
  function addAttributeMappingRow(list_id, del_class, e) {
    e.preventDefault();

    var parent = $(list_id)
    $(parent).children().last().clone().appendTo(parent);
    var newChild = $(parent).children().last();
    $(newChild).find('input').val('');
    $(newChild).find('input').val('').prop('required', true);
    $(newChild).find('.dropdown-toggle').remove();
    $(newChild).find('.dropdown-menu').remove();
    $(newChild).find('.bs-title-option').remove();
    $(newChild).find('select').selectpicker('destroy');
    $(newChild).find('select').selectpicker();
    $(newChild).find('select').selectpicker().prop('required', true);

    $(del_class).off('click');
    $(del_class).click(async function(e){
      deleteAttributeMappingRow(this, e);
    });
  }
  function deleteAttributeMappingRow(elem, e) {
    e.preventDefault();
    if(!$(elem).parent().parent().parent().find('select').prop('required'))
      return true;
    if ($(elem).parent().parent().parent().parent().children().length > 1)
      $(elem).parent().parent().parent().remove();
  }
  function addRedirectUrlRow(list_id, del_class, e) {
    e.preventDefault();

    var parent = $(list_id)
    $(parent).children().last().clone().appendTo(parent);
    var newChild = $(parent).children().last();
    $(newChild).find('input').val('');

    $(del_class).off('click');
    $(del_class).click(async function(e){
      deleteRedirectUrlRow(this, e);
    });
  }
  function deleteRedirectUrlRow(elem, e) {
    e.preventDefault();
    if ($(elem).parent().parent().parent().parent().children().length > 2)
      $(elem).parent().parent().parent().remove();
  }
});

// ACME: certificates and settings of the acme container through mailcow-pm
jQuery(function($){
  var service = 'acme';
  var pane = $('#tab-services-acme');
  if (!pane.length) {
    return;
  }
  var NAMES = ['ONLY_MAILCOW_HOSTNAME', 'AUTODISCOVER_SAN', 'ADDITIONAL_SAN', 'ENABLE_SSL_SNI'];
  var LE_STAGING_DIRECTORY = 'https://acme-staging-v02.api.letsencrypt.org/directory';
  var data = null;
  // after a click on Save with missing or invalid values, those fields are marked red like in 011-api.js
  var attempted = false;

  function post(url, items, attr) {
    $.ajax({
      type: 'POST',
      dataType: 'json',
      url: '/api/v1/' + url + '/' + service,
      data: {
        'items': JSON.stringify(items),
        'attr': JSON.stringify(attr),
        'csrf_token': csrf_token
      },
      complete: function() {
        window.location = window.location.href.split('#')[0];
      }
    });
  }

  function fmt(text, value) {
    return text.replace('%d', value);
  }

  function time(ts) {
    return ts ? new Date(ts * 1000).toLocaleString([], {dateStyle: 'short', timeStyle: 'short'}) : '-';
  }

  function bool(value) {
    return /^(y|yes)$/i.test(value || '') ? 'y' : 'n';
  }

  function issuer(text) {
    var o = /(?:^|,\s*)O\s*=\s*([^,]+)/.exec(text || '');
    var cn = /(?:^|,\s*)CN\s*=\s*([^,]+)/.exec(text || '');
    if (o && cn) {
      return o[1].trim() + ' (' + cn[1].trim() + ')';
    }
    return cn ? cn[1].trim() : (o ? o[1].trim() : '-');
  }

  function date(ts) {
    return ts ? new Date(ts * 1000).toLocaleDateString() : '-';
  }

  function expiry(cert) {
    var days = Math.floor((cert.not_after * 1000 - Date.now()) / 86400000);
    var text = days < 0 ? lang_acme.expired : (days === 0 ? lang_acme.expires_today : fmt(lang_acme.expires_in, days));
    var title = lang_acme.valid_until + ' ' + time(cert.not_after) + (cert.renew_at ? ', ' + lang_acme.renew_from + ' ' + time(cert.renew_at) : '');
    return $('<span>').addClass(days < 7 ? 'text-danger' : (days < 21 ? 'text-warning' : 'text-success')).attr('title', title).text(text);
  }

  function setting(name) {
    return (data && data.byName[name]) || {value: null, source: null, applied: null, type: ''};
  }

  // value the container uses now, bools as y or n
  function original(name) {
    var s = setting(name);
    var value = s.value === null ? '' : String(s.value);
    return s.type === 'bool' ? bool(value) : value;
  }

  function serviceStatus() {
    return (data && data.status && data.status.service_status) || {};
  }

  // without ACME_KEY_TYPE in mailcow.conf the container keeps the type of the current certificate
  function keyTypeOriginal() {
    return original('ACME_KEY_TYPE') || serviceStatus().key_type || 'rsa';
  }

  // type of the server certificate the services present now
  function servedKeyType() {
    var server = $.grep(serviceStatus().certificates || [], function(folder) { return folder.server === true; })[0];
    var cert = server && server.certificates && server.certificates[0];
    return cert ? String(cert.type).toLowerCase() : null;
  }

  function current(name) {
    var input = pane.find('[data-setting="' + name + '"]');
    if (input.is(':checkbox')) {
      return input.prop('checked') ? 'y' : 'n';
    }
    return $.trim(input.val() || '');
  }

  // provider whose directory the container uses now; LE_STAGING=y from mailcow.conf is the Let's Encrypt staging directory
  function caOriginal() {
    var directory = original('LE_STAGING') === 'y' ? LE_STAGING_DIRECTORY : original('DIRECTORY_URL');
    var options = $('#acme_provider option');
    if (!directory) {
      return options.filter('[data-default="y"]').val();
    }
    var match = options.filter(function() { return $(this).data('directory') === directory; });
    return match.length ? match.first().val() : 'custom';
  }

  function provider() {
    return $('#acme_provider option:selected');
  }

  function dnsProvider() {
    return $('#acme_dns_provider option:selected');
  }

  function dnsApi() {
    return $('#acme_dns_provider').val() || '';
  }

  // a DNS API from mailcow.conf that the UI does not offer (local tools, own scripts): nothing is selected and the
  // state line names it, its access data belongs in dns-01.conf
  function dnsUnlisted() {
    var api = original('ACME_DNS_PROVIDER');
    return api && !dnsApi() ? api : '';
  }

  function dnsFields() {
    var fields = dnsProvider().data('fields');
    return $.isArray(fields) ? fields : [];
  }

  // fields of the selected DNS API as the list of the acme image names them: the variables of acme.sh with their type.
  // Stored values are never shown.
  function renderDnsFields() {
    var stored = dnsApi() === original('ACME_DNS_PROVIDER') ? (setting('ACME_DNS_CREDENTIALS').keys || []) : [];
    var box = $('#acme_dns_fields');
    box.empty();
    $.each(dnsFields(), function(i, field) {
      var id = 'acme_dns_' + field.key;
      box.append($('<div class="row mb-2">').append(
        $('<div class="col-md-3 d-flex align-items-start justify-content-md-end pt-md-2">')
          .append($('<label class="control-label">').attr('for', id).text(field.key + ':')),
        $('<div class="col-12 col-md-9 col-lg-4">').append($('<input class="form-control" spellcheck="false">').attr({
          type: field.type === 'secret' ? 'password' : 'text',
          id: id,
          autocomplete: field.type === 'secret' ? 'new-password' : 'off',
          placeholder: $.inArray(field.key, stored) >= 0 ? lang_acme.secret_set : (field.type === 'url' ? 'https://' : ''),
          'data-dns-key': field.key,
          'data-dns-type': field.type
        }))
      ));
    });
  }

  function dnsTyped() {
    return $('#acme_dns_fields [data-dns-key]').filter(function() { return $.trim($(this).val()) !== ''; });
  }

  // access data stored in the UI that saving removes: new values replace all of it, another DNS API takes none of it
  function dnsDropped(v) {
    if (v.ACME_DNS_CREDENTIALS === '' && v.ACME_DNS_PROVIDER === original('ACME_DNS_PROVIDER')) {
      return [];
    }
    var typed = $.map(v.ACME_DNS_CREDENTIALS.split(/\r?\n/), function(line) {
      var match = /^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=/.exec(line);
      return match ? match[1] : null;
    });
    return $.grep(setting('ACME_DNS_CREDENTIALS').keys || [], function(key) { return $.inArray(key, typed) < 0; });
  }

  // bootstrap-select (013-mailcow.js) shows the value only when set through it
  function setSelect(select, value) {
    if (select.data('selectpicker')) {
      select.selectpicker('val', value);
    } else {
      select.val(value);
    }
  }

  function choice(name) {
    return pane.find('input[name="' + name + '"]:checked').val() || '';
  }

  function values() {
    var result = {};
    pane.find('[data-setting]').each(function() {
      result[$(this).data('setting')] = current($(this).data('setting'));
    });
    var selected = provider();
    if (selected.val() === caOriginal()) {
      result.LE_STAGING = original('LE_STAGING');
      if (selected.val() !== 'custom') {
        result.DIRECTORY_URL = original('DIRECTORY_URL');
      } else if (original('LE_STAGING') === 'y') {
        // LE_STAGING=y from mailcow.conf is shown as an own service with the staging directory
        if (result.DIRECTORY_URL === LE_STAGING_DIRECTORY) {
          result.DIRECTORY_URL = original('DIRECTORY_URL');
        } else {
          result.LE_STAGING = 'n';
        }
      }
    } else {
      result.LE_STAGING = 'n';
      if (selected.val() !== 'custom') {
        result.DIRECTORY_URL = selected.data('default') === 'y' ? '' : selected.data('directory');
      }
    }
    result.ACME_DNS_CHALLENGE = choice('acme_challenge') === 'dns' ? 'y' : 'n';
    var keyType = choice('acme_key_type');
    result.ACME_KEY_TYPE = keyType === keyTypeOriginal() ? original('ACME_KEY_TYPE') : keyType;
    result.ACME_DNS_PROVIDER = dnsApi() || original('ACME_DNS_PROVIDER');
    result.ACME_DNS_CREDENTIALS = $.map(dnsTyped(), function(input) {
      return $(input).data('dns-key') + '=' + $.trim($(input).val());
    }).join('\n');
    return result;
  }

  function changes() {
    var attr = {};
    var v = values();
    $.each(v, function(name, value) {
      if (data.byName[name] && value !== original(name)) {
        attr[name] = value;
      }
    });
    if ('ACME_DNS_PROVIDER' in attr && !('ACME_DNS_CREDENTIALS' in attr) && data.byName.ACME_DNS_CREDENTIALS && dnsDropped(v).length) {
      attr.ACME_DNS_CREDENTIALS = '';
    }
    return attr;
  }

  // settings that need a value now: marked with * and checked when saving
  function requiredSettings() {
    var result = {};
    var selected = provider();
    if (selected.val() === 'custom') {
      result.DIRECTORY_URL = true;
    }
    if (selected.data('eab') === 'required') {
      result.ACME_EAB_KID = true;
      if (!setting('ACME_EAB_HMAC_KEY').set) {
        result.ACME_EAB_HMAC_KEY = true;
      }
    }
    return result;
  }

  function invalid(v) {
    var result = {};
    if (provider().val() === 'custom' && !/^https:\/\/[^\s"'`\\]+$/i.test(v.DIRECTORY_URL)) {
      result.DIRECTORY_URL = true;
    }
    if (provider().data('eab') === 'required') {
      if (!v.ACME_EAB_KID) {
        result.ACME_EAB_KID = true;
      }
      if (!v.ACME_EAB_HMAC_KEY && !setting('ACME_EAB_HMAC_KEY').set) {
        result.ACME_EAB_HMAC_KEY = true;
      }
    }
    if (v.ACME_ACCOUNT_EMAIL && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v.ACME_ACCOUNT_EMAIL)) {
      result.ACME_ACCOUNT_EMAIL = true;
    }
    if (v.ACME_DNS_CHALLENGE === 'y' && !v.ACME_DNS_PROVIDER) {
      result.ACME_DNS_PROVIDER = true;
    }
    // values without spaces, ' and \, a text field with names and IDs, a url field only with an https address
    $('#acme_dns_fields [data-dns-key]').each(function() {
      var value = $.trim($(this).val());
      var type = $(this).data('dns-type');
      if (/[\s'\\]/.test(value) || (type === 'text' && !/^([A-Za-z0-9_][A-Za-z0-9._~:+=@,-]*)?$/.test(value))
        || (type === 'url' && value !== '' && !/^https:\/\/[^\s"'`\\<>]+$/i.test(value))) {
        result['dns:' + $(this).data('dns-key')] = true;
      }
    });
    if (!/^[a-z0-9.*,\s-]*$/i.test(v.ADDITIONAL_SAN)) {
      result.ADDITIONAL_SAN = true;
    }
    if (v.ACME_EAB_KID && !/^[A-Za-z0-9._~:+\/=-]{1,256}$/.test(v.ACME_EAB_KID)) {
      result.ACME_EAB_KID = true;
    }
    if (v.ACME_EAB_HMAC_KEY && !/^[A-Za-z0-9_+\/=-]{8,512}$/.test(v.ACME_EAB_HMAC_KEY)) {
      result.ACME_EAB_HMAC_KEY = true;
    }
    if (v.ACME_CA_CERT && (v.ACME_CA_CERT.indexOf('-----BEGIN CERTIFICATE-----') < 0 || /PRIVATE KEY/.test(v.ACME_CA_CERT))) {
      result.ACME_CA_CERT = true;
    }
    return result;
  }

  function update() {
    if (!data) {
      return;
    }
    var selected = provider();
    var shown = {
      ca: selected.val(),
      challenge: choice('acme_challenge'),
      eab: selected.data('eab') === 'none' ? 'n' : 'y',
      eabrequired: selected.data('eab') === 'required' ? 'y' : 'n',
      test: (selected.data('test') === 'y' || (selected.val() === 'custom' && current('DIRECTORY_URL') === LE_STAGING_DIRECTORY)) ? 'y' : 'n'
    };
    $('#acme_provider_website').attr('href', selected.data('website') || '#').toggleClass('d-none', !selected.data('website'));
    pane.find('[data-show]').each(function() {
      var condition = String($(this).data('show')).split('=');
      var value = condition[0] in shown ? shown[condition[0]] : current(condition[0]);
      $(this).toggleClass('d-none', value !== condition[1]);
    });
    var only = current('ONLY_MAILCOW_HOSTNAME') === 'y';
    pane.find('[data-setting="AUTODISCOVER_SAN"], [data-setting="ADDITIONAL_SAN"]').prop('disabled', only);
    // with TLSA records that do not cover the other key, senders with DANE stop delivering after the switch
    var tlsa = serviceStatus().tlsa || {};
    var keyType = choice('acme_key_type');
    var served = servedKeyType();
    var key = (tlsa.keys || {})[keyType];
    var tlsaWarning = !!(keyType && served && keyType !== served && key && (tlsa.records || []).length && $.inArray(key, tlsa.records) < 0);
    $('#acme_key_type_tlsa').toggleClass('d-none', !tlsaWarning)
      .find('span').text(tlsaWarning ? lang_acme.key_type_tlsa.replace('%s', keyType.toUpperCase()) : '');

    var attr = changes();
    var errors = invalid(values());
    if ($.isEmptyObject(errors)) {
      attempted = false;
    }
    var required = requiredSettings();
    pane.find('[data-setting]').each(function() {
      var name = $(this).data('setting');
      $(this).prop('required', required[name] === true).toggleClass('inputMissingAttr', attempted && errors[name] === true);
      $('label[for="' + this.id + '"] .acme-required-mark').toggleClass('d-none', required[name] !== true);
    });
    $('label[for="acme_dns_provider"] .acme-required-mark').toggleClass('d-none', shown.challenge !== 'dns');
    $('button[data-id="acme_dns_provider"]').toggleClass('inputMissingAttr', attempted && errors.ACME_DNS_PROVIDER === true);
    $('#acme_dns_fields [data-dns-key]').each(function() {
      $(this).toggleClass('inputMissingAttr', attempted && errors['dns:' + $(this).data('dns-key')] === true);
    });
    renderCredentials();
    var count = Object.keys(attr).length;
    var text = count === 0 ? lang_acme.no_changes : (count === 1 ? lang_acme.change_one : fmt(lang_acme.changes, count));
    if (count) {
      text += ' ' + lang_acme.changes_apply;
      if (NAMES.some(function(name) { return name in attr; })) {
        text += ' ' + lang_acme.changes_names;
      }
      if ('LE_STAGING' in attr || 'DIRECTORY_URL' in attr) {
        text += ' ' + lang_acme.changes_ca;
      }
      if ('ACME_KEY_TYPE' in attr) {
        text += ' ' + lang_acme.changes_key_type;
      }
    }
    // another provider is an edit before its fields are filled, Save then marks them
    var dirty = count > 0 || provider().val() !== caOriginal();
    // one button: discard the edits, without edits reset the values of the UI to mailcow.conf
    var state = overrides();
    var revert = $('#acme_revert').prop('disabled', !dirty && !state.ui.length);
    if (!dirty && state.ui.length) {
      revert.data('mode', 'reset').empty().append($('<i class="bi bi-arrow-counterclockwise">'), ' ', document.createTextNode(lang_acme.reset_all));
    } else {
      revert.data('mode', 'discard').text(lang_acme.discard);
    }
    $('#acme_changes').text(count === 0 && state.text ? state.text : text);
    $('#acme_save').prop('disabled', !dirty);
  }

  // setting => lang key of its label in the form
  var LABELS = {
    LE_STAGING: 'ca_choice', DIRECTORY_URL: 'ca_choice', ACME_ACCOUNT_EMAIL: 'account_email', ACME_DNS_CHALLENGE: 'challenge_choice',
    ACME_DNS_PROVIDER: 'dns_provider', ACME_DNS_CREDENTIALS: 'dns_credentials', ACME_EAB_KID: 'eab_kid', ACME_EAB_HMAC_KEY: 'eab_hmac_key',
    ACME_CA_CERT: 'ca_cert', ACME_KEY_TYPE: 'key_type'
  };

  function labels(names) {
    var result = [];
    $.each(names, function(i, name) {
      var text = lang_acme[LABELS[name] || name.toLowerCase()] || name;
      if ($.inArray(text, result) < 0) {
        result.push(text);
      }
    });
    return result.join(', ');
  }

  // values set in the UI (reset together) and values the container has not taken over yet
  function overrides() {
    var ui = [];
    var global = [];
    var pending = [];
    $.each(data.settings || [], function(i, s) {
      if (s.source === 'ui') {
        ui.push(s.name);
      } else if (s.source === 'global') {
        global.push(s.name);
      }
      if (s.applied === false) {
        pending.push(s.name);
      }
    });
    var parts = [];
    if (ui.length) {
      parts.push(lang_acme.overrides_ui + ': ' + labels(ui) + '.');
    }
    if (global.length) {
      parts.push(lang_acme.overrides_global + ': ' + labels(global) + '.');
    }
    if (pending.length) {
      parts.push(lang_acme.pending_list + ': ' + labels(pending) + '.');
    }
    return {ui: ui, text: parts.join(' ')};
  }

  function fill() {
    attempted = false;
    pane.find('[data-setting]').each(function() {
      var name = $(this).data('setting');
      if ($(this).is(':checkbox')) {
        $(this).prop('checked', original(name) === 'y');
      } else {
        $(this).val(original(name));
      }
    });
    // secrets are never shown, a new value replaces the stored one
    pane.find('[data-secret]').each(function() {
      if ($(this).data('placeholder') === undefined) {
        $(this).data('placeholder', $(this).attr('placeholder') || '');
      }
      $(this).attr('placeholder', setting($(this).data('setting')).set ? lang_acme.secret_set : $(this).data('placeholder'));
    });
    if (original('LE_STAGING') === 'y') {
      $('#acme_DIRECTORY_URL').val(LE_STAGING_DIRECTORY);
    }
    setSelect($('#acme_provider'), caOriginal());
    setSelect($('#acme_dns_provider'), $('#acme_dns_provider option').filter(function() {
      return this.value === original('ACME_DNS_PROVIDER');
    }).length ? original('ACME_DNS_PROVIDER') : '');
    renderDnsFields();
    pane.find('input[name="acme_challenge"][value="' + (original('ACME_DNS_CHALLENGE') === 'y' ? 'dns' : 'http') + '"]').prop('checked', true);
    pane.find('input[name="acme_key_type"][value="' + keyTypeOriginal() + '"]').prop('checked', true);
    update();
  }

  var certificatesTable = null;

  // one row per certificate folder: the server first, the names for the child row
  function certificateRows(status) {
    var server = status.service_status && status.service_status.acme_server;
    var folders = ((status.service_status && status.service_status.certificates) || []).slice();
    folders.sort(function(a, b) {
      return (b.server === true) - (a.server === true) || a.name.localeCompare(b.name, undefined, {numeric: true});
    });
    return $.map(folders, function(folder) {
      var certs = folder.certificates || [];
      var domains = $.isArray(folder.domains) ? folder.domains : [];
      var earliest = null;
      $.each(certs, function(i, cert) {
        if (cert.not_after && (earliest === null || cert.not_after < earliest.not_after)) {
          earliest = cert;
        }
      });
      var issuerNames = $.map(certs, function(cert) { return issuer(cert.issuer); });
      return {
        name: folder.name,
        count: domains.length,
        type: $.map(certs, function(cert) { return cert.type; }).join(', '),
        expires: earliest,
        issuer: $.grep(issuerNames, function(name, i) { return $.inArray(name, issuerNames) === i; }).join(', '),
        other: $.grep(certs, function(cert) { return cert.acme_server && server && cert.acme_server !== server; }).length > 0,
        domains: domains
      };
    });
  }

  function renderCertificates(status) {
    var rows = certificateRows(status);
    if (certificatesTable) {
      certificatesTable.clear().rows.add(rows).draw();
      return;
    }
    certificatesTable = $('#acme_certificates').DataTable({
      responsive: true,
      stateSave: true,
      pageLength: pagination_size,
      order: [],
      dom: "<'row'<'col-sm-12 col-md-6'f><'col-sm-12 col-md-6'l>>" +
           "tr" +
           "<'row'<'col-sm-12 col-md-5'i><'col-sm-12 col-md-7'p>>",
      language: $.extend({}, lang_datatables, {emptyTable: lang_acme.no_certificates}),
      data: rows,
      columns: [
        {
          // placeholder for the toggle of the names
          title: '',
          data: null,
          searchable: false,
          orderable: false,
          defaultContent: ''
        },
        {
          title: lang_acme.col_certificate,
          data: 'name',
          render: $.fn.dataTable.render.text()
        },
        {
          title: lang_acme.col_names,
          data: 'count'
        },
        {
          title: lang_acme.col_type,
          data: 'type',
          render: $.fn.dataTable.render.text()
        },
        {
          title: lang_acme.col_expires,
          data: 'expires',
          render: function(cert, type) {
            if (type !== 'display') {
              return cert ? cert.not_after : 0;
            }
            return cert ? expiry(cert).prop('outerHTML') : '-';
          }
        },
        {
          title: lang_acme.col_issuer,
          data: 'issuer',
          render: function(issuers, type, row) {
            if (type !== 'display') {
              return issuers;
            }
            return escapeHtml(issuers) + (row.other ? '<div class="small text-warning">' + escapeHtml(lang_acme.other_ca) + '</div>' : '');
          }
        },
        {
          title: lang_acme.col_names,
          data: 'domains',
          className: 'none',
          render: function(domains, type) {
            if (type !== 'display') {
              return domains.join(' ');
            }
            return '<ul class="list-unstyled mb-0" style="column-width: 16rem;">' + $.map(domains, function(domain) {
              return '<li>' + escapeHtml(domain) + '</li>';
            }).join('') + '</ul>';
          }
        }
      ]
    });
  }

  function renderJob(job) {
    var parts = [];
    if (job && job.state === 'running') {
      parts.push(lang_acme.running);
    } else if (job) {
      if (job.last_end) {
        var result = {0: lang_acme.result_ok, 3: lang_acme.result_unvalidated, 4: lang_acme.result_skip}[job.last_exit] || lang_acme.result_error;
        parts.push(lang_acme.last_run + ': ' + time(job.last_end) + ' (' + result + ')');
      }
      parts.push(lang_acme.next_run + ': ' + (job.next_run ? time(job.next_run) : lang_acme.no_automatic_run));
    }
    $('#acme_job').text(parts.join(', '));
  }

  // keepForm: only the state, edits in the form stay (button "Refresh")
  function render(result, keepForm) {
    data = result;
    data.byName = {};
    $.each(result.settings || [], function(i, s) {
      data.byName[s.name] = s;
    });
    var status = result.status || {};
    var serviceStatus = status.service_status || {};
    $('#acme_unreachable').toggleClass('d-none', result.reachable === true);
    $('#acme_settings_error').toggleClass('d-none', !status.settings_error)
      .text(status.settings_error ? lang_acme.settings_error + ' ' + status.settings_error : '');
    $('#acme_skip').toggleClass('d-none', bool(serviceStatus.skip_lets_encrypt) !== 'y');
    $('#acme_hostname').text(serviceStatus.mailcow_hostname || '-');
    renderCertificates(status);
    renderJob(status.jobs && status.jobs.acme);
    var ca = serviceStatus.ca_certificates || [];
    $('#acme_ca_in_use').text(ca.length ? lang_acme.ca_cert_in_use + ': ' + $.map(ca, function(c) {
      return issuer(c.subject) + ' (' + lang_acme.valid_until + ' ' + date(c.not_after) + ')';
    }).join(', ') + (ca[0].source === 'file' ? ' (data/conf/acme/ca.pem)' : '') : '');
    // null when the container cannot tell which names data/conf/acme/dns-01.conf holds
    data.dnsFileKeys = serviceStatus.dns_credentials ? (serviceStatus.dns_credentials.file || []) : null;
    if (keepForm) {
      update();
    } else {
      fill();
    }
  }

  function renderCredentials() {
    var v = values();
    var ui = setting('ACME_DNS_CREDENTIALS').keys || [];
    var file = data.dnsFileKeys || [];
    var dropped = dnsDropped(v);
    var parts = [];
    if (ui.length) {
      parts.push(lang_acme.dns_credentials_ui + ': ' + ui.join(', '));
    }
    if (file.length) {
      parts.push((ui.length ? lang_acme.dns_credentials_file_unused : lang_acme.dns_credentials_file) + ': ' + file.join(', '));
    }
    if (dropped.length) {
      parts.push(lang_acme.dns_removed + ' ' + dropped.join(', '));
    }
    var none = v.ACME_DNS_CREDENTIALS === '' && dropped.length === ui.length && !file.length;
    if (none && v.ACME_DNS_PROVIDER) {
      parts.push(lang_acme.dns_credentials_missing);
    }
    if (dnsUnlisted()) {
      parts.push(lang_acme.dns_unlisted.replace('%s', dnsUnlisted()));
    }
    $('#acme_dns_credentials_state').toggleClass('text-warning', dropped.length > 0 || none)
      .text($.map(parts, function(part) { return part.replace(/\.$/, ''); }).join('. ') + (parts.length ? '.' : ''));
  }

  function load(stateOnly) {
    var keepForm = stateOnly === true && data !== null && !$.isEmptyObject(changes());
    $('#acme_refresh').prop('disabled', true);
    $.ajax({
      url: '/api/v1/get/service_settings/' + service,
      dataType: 'json',
      cache: false,
      success: function(result) {
        render(result, keepForm);
      },
      complete: function() {
        $('#acme_refresh').prop('disabled', false);
      }
    });
  }

  $(document).on('shown.bs.tab', '[data-bs-target="#tab-services-acme"]', load);
  if (pane.hasClass('active')) {
    load();
  }

  $('#acme_dns_provider').on('change', renderDnsFields);
  pane.on('input change', 'input, textarea, select', update);
  $('#acme_form').on('submit', function(e) {
    e.preventDefault();
    var attr = changes();
    if (!$.isEmptyObject(invalid(values()))) {
      attempted = true;
      update();
      pane.find('.inputMissingAttr:visible').first().trigger('focus');
      return;
    }
    if (!$.isEmptyObject(attr)) {
      post('edit/service_settings', [service], attr);
    }
  });
  $('#acme_revert').on('click', function() {
    if ($(this).data('mode') !== 'reset') {
      fill();
      return;
    }
    var names = overrides().ui;
    if (names.length && confirm(lang_acme.reset_confirm)) {
      post('delete/service_settings', names, {});
    }
  });
  $('#acme_run').on('click', function() {
    post('edit/service_job', [service], {});
  });
  $('#acme_refresh').on('click', function() {
    load(true);
  });
});
