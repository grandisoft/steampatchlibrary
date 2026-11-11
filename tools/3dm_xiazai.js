$(document).ready(function () {
	if($("#xzhzdownurl").length > 0){
		//加载下载
		var url = $("#xzhzdownurl").val();
		url = url.indexOf('https://so.wsyhn.com') == -1 ? ('https://so.wsyhn.com:4433'+url) :url;
		$("#window").html('<iframe id="window_down" src="'+url+'" width="100%" height="480" frameborder="no" border="no" scrolling="no"></iframe>');
	}
});
function hideXiazai() {
	$('#window_bg').hide();
	var url = $("#xzhzdownurl").val();

	url = url.indexOf('https://so.wsyhn.com') == -1 ? ('https://so.wsyhn.com:4433'+url) :url;
	$("#window").html('<iframe id="window_down" src="'+url+'" width="100%" height="480" frameborder="no" border="no" scrolling="no"></iframe>');
}
function showXiazai(auth){
	if($("#aid").length>0){
		if (typeof auth === 'undefined' || auth === null) {
			auth = '匿名';
		}
		var downiaid = $("#aid").val();
		$('#window_bg').show();
		let src=$("#window_down").attr("src");
		$("#window_down").attr("src",src+"&auth='"+auth+"'")
		downcount('game',downiaid);
	}
}