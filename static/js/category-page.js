document.addEventListener("DOMContentLoaded", function(){

/* =====================================================
   MODERN CATEGORY SORT
===================================================== */


const sortSelect =
document.getElementById(
    "categorySort"
);



if(sortSelect){

    sortSelect.addEventListener(
        "change",
        function(){

            const form =
            this.closest("form");

            if(form){

                form.submit();
            }

        }
    );

}

/* =====================================================
 CATEGORY FILTER TABS
===================================================== */

const categoryTabs =
document.querySelectorAll(
".category-tab"
);



const categoryCards =
document.querySelectorAll(
".category-card"
);





categoryTabs.forEach(function(tab){



tab.addEventListener(
"click",
function(){



// remove active state

categoryTabs.forEach(function(btn){

btn.classList.remove(
"active"
);

});




// activate clicked tab

this.classList.add(
"active"
);




const filter =
this.dataset.filter;





categoryCards.forEach(function(card){



const status =
card.dataset.status;

if(
filter === "all"
){

card.style.display =
"";

}

else if(
status === filter
){

card.style.display =
"";

}

else{
card.style.display =
"none";

}

});

});

});

/* =====================================================
   CSRF
===================================================== */

function getCookie(name){
    let value = null;

    if(document.cookie && document.cookie !== ""){

        document.cookie
        .split(";")
        .forEach(function(cookie){

            cookie = cookie.trim();

            if(cookie.startsWith(name + "=")){

                value =
                decodeURIComponent(
                    cookie.substring(
                        name.length + 1
                    )
                );
            }
        });
    }

    return value;
}

const csrfToken =
getCookie("csrftoken");

/* =====================================================
   CATEGORY DRAWER ELEMENTS
===================================================== */

const drawer =
document.getElementById(
    "categoryEditPanel"
);

const overlay =
document.getElementById(
    "categoryEditOverlay"
);


const closeBtn =
document.getElementById(
    "categoryEditClose"
);


const drawerContent =
document.getElementById(
    "categoryEditContent"
);

/* =====================================================
   OPEN DRAWER
===================================================== */

function openCategoryDrawer(){

    if(!drawer)
        return;

    drawer.classList.add(
        "show"
    );

    if(overlay){

        overlay.classList.add(
            "show"
        );

    }

    document.body.style.overflow =
    "hidden";

}

/* =====================================================
   CLOSE DRAWER
===================================================== */

function closeCategoryDrawer(){

    if(drawer){

        drawer.classList.remove(
            "show"
        );
    }

    if(overlay){

        overlay.classList.remove(
            "show"
        );

    }

    document.body.style.overflow =
    "";

}

if(closeBtn){

    closeBtn.addEventListener(
        "click",
        closeCategoryDrawer
    );

}

if(overlay){

    overlay.addEventListener(
        "click",
        closeCategoryDrawer
    );

}

/* =====================================================
   LOAD CREATE + EDIT FORM
===================================================== */

function loadCategoryForm(url){

    openCategoryDrawer();

    drawerContent.innerHTML = `

    <div class="category-loading">

        <div class="category-loading-line large"></div>

        <div class="category-loading-line"></div>

        <div class="category-loading-line"></div>

        <div class="category-loading-line"></div>

    </div>

    `;

    fetch(
        url,
        {

        method:"GET",

        headers:{

            "X-Requested-With":
            "XMLHttpRequest"

        }

        }
    )

    .then(function(response){

        if(!response.ok){
            throw new Error();

        }

        return response.text();

    })

    .then(function(html){

        drawerContent.innerHTML =
        html;

        bindCategoryForm();

    })

    .catch(function(){

        drawerContent.innerHTML = `

        <div class="alert alert-danger">

        Unable to load category form.

        </div>

        `;

    });

}

/* =====================================================
   CREATE CATEGORY BUTTON
===================================================== */


document
.querySelectorAll(
".category-create-btn"
)
.forEach(function(button){

button.addEventListener(
"click",
function(e){

    e.preventDefault();

    e.stopPropagation();

    loadCategoryForm(
        this.dataset.url
    );

},
true);

});

/* =====================================================
   EDIT CATEGORY BUTTON
===================================================== */

document
.querySelectorAll(
".category-edit-btn"
)
.forEach(function(button){

button.addEventListener(
"click",
function(e){

    e.preventDefault();

    e.stopPropagation();

    e.stopImmediatePropagation();

    loadCategoryForm(
        this.dataset.url
    );

},
true);

});

/* =====================================================
DELETE CATEGORY MODAL
===================================================== */


const deleteModal =
document.getElementById(
"deleteModal"
);


const deleteContent =
document.getElementById(
"deleteModalContent"
);





document
.querySelectorAll(
".delete-category-btn"
)
.forEach(function(btn){



btn.addEventListener(
"click",
function(){



fetch(
this.dataset.url,
{


headers:{

"X-Requested-With":
"XMLHttpRequest"

}


}

)


.then(
response =>
response.text()
)


.then(function(html){



deleteContent.innerHTML =
html;



deleteModal.classList.add(
"show"
);



bindDeleteForm();



});


});



});







function bindDeleteForm(){



const form =
document.getElementById(
"deleteCategoryForm"
);



const cancel =
document.getElementById(
"cancelDelete"
);





if(cancel){


cancel.onclick=function(){


deleteModal.classList.remove(
"show"
);


};


}







if(form){



form.addEventListener(
"submit",
function(e){



e.preventDefault();



fetch(
this.action,
{


method:"POST",


headers:{


"X-CSRFToken":
csrfToken,


"X-Requested-With":
"XMLHttpRequest"


},


body:
new FormData(this)


}

)


.then(
response =>
response.json()
)

.then(function(data){

if(data.success){

showCategoryToast(
data.message
);

setTimeout(function(){

location.reload();

},700);

}

});

});
}
}

/* =====================================================
   FORM HANDLER
===================================================== */

function bindCategoryForm(){

const form =
drawerContent.querySelector(
"form"
);

if(!form)
    return;







/* ===============================
   IMAGE PREVIEW
================================ */


const imageInput =
drawerContent.querySelector(
"#id_image"
);



if(imageInput){



imageInput.addEventListener(
"change",
function(){



const file =
this.files[0];


if(!file)
return;



const preview =
drawerContent.querySelector(
"#imagePreview"
);



if(!preview)
return;




const reader =
new FileReader();



reader.onload =
function(e){



preview.innerHTML = `


<img src="${e.target.result}"
style="
width:100%;
height:100%;
object-fit:cover;
border-radius:16px;
">


`;



};



reader.readAsDataURL(file);



});



}







/* ===============================
   ICON PREVIEW
================================ */


const iconInput =
drawerContent.querySelector(
"#id_icon"
);



if(iconInput){



iconInput.addEventListener(
"input",
function(){



const icon =
drawerContent.querySelector(
"#iconPreview i"
);



if(icon){



icon.className =
this.value ||
"fas fa-layer-group";



}



});



}







/* ===============================
   COLOR PREVIEW
================================ */


const colorInput =
drawerContent.querySelector(
"#id_color"
);



if(colorInput){



colorInput.addEventListener(
"input",
function(){



const box =
drawerContent.querySelector(
"#iconPreview"
);



if(box){



box.style.background =
this.value;



}



});



}









/* ===============================
   AJAX SAVE
================================ */


form.addEventListener(
"submit",
function(e){



e.preventDefault();




const formData =
new FormData(this);





fetch(
this.action,
{


method:"POST",


headers:{


"X-CSRFToken":
csrfToken,


"X-Requested-With":
"XMLHttpRequest"


},


body:
formData



}

)

.then(function(response){


return response.json();



})

.then(function(data){



if(data.success){



showCategoryToast(
data.message ||
"Category saved successfully"
);



setTimeout(
function(){


window.location.reload();


},
900
);



}


else{


drawerContent.insertAdjacentHTML(
"afterbegin",

`

<div class="alert alert-danger">

Please correct the errors.

</div>

`

);



}



})


.catch(function(){



showCategoryToast(
"Unable to save category",
true
);



});



});



}









/* =====================================================
   TOAST
===================================================== */


function showCategoryToast(
message,
error=false
){



const toast =
document.getElementById(
"categoryToast"
);



if(!toast)
return;



toast.innerHTML =
message;



toast.style.background =
error
?
"#dc2626"
:
"#16a34a";



toast.classList.add(
"show"
);



setTimeout(
function(){


toast.classList.remove(
"show"
);


},
3000
);



}










/* =====================================================
   BULK SELECT
===================================================== */


const checkboxes =
document.querySelectorAll(
".category-select"
);



const bulkToolbar =
document.getElementById(
"bulkToolbar"
);



const selectedCount =
document.getElementById(
"selectedCount"
);




function updateSelection(){



let count = 0;



checkboxes.forEach(function(box){



const card =
box.closest(
".category-card"
);



if(box.checked){



count++;


card.classList.add(
"selected"
);



}

else{


card.classList.remove(
"selected"
);


}



});




if(selectedCount){

selectedCount.innerText =
count;

}



if(bulkToolbar){


bulkToolbar.classList.toggle(
"show",
count > 0
);


}



}




checkboxes.forEach(function(box){


box.addEventListener(
"change",
updateSelection
);


});











/* =====================================================
   SORTABLE
===================================================== */


const grid =
document.getElementById(
"categoryGrid"
);



if(
grid &&
typeof Sortable !== "undefined"
){



Sortable.create(
grid,
{


animation:250,


handle:
".drag-handle",


ghostClass:
"sortable-ghost",



onEnd:function(){


saveCategoryOrder();


}



}

);



}






function saveCategoryOrder(){



let order=[];



document
.querySelectorAll(
".category-card"
)
.forEach(function(card,index){



order.push({

id:
card.dataset.id,


position:
index


});



});





fetch(
"/catalog/categories/reorder/",
{


method:"POST",


headers:{


"Content-Type":
"application/json",


"X-CSRFToken":
csrfToken


},


body:
JSON.stringify(order)



}

);



}



});

/* =====================================================
   AUTO SEARCH FILTER
===================================================== */


const searchInput =
document.getElementById(
    "categorySearch"
);


const filterForm =
document.getElementById(
    "categoryFilterForm"
);



let searchTimer;



if(searchInput && filterForm){


searchInput.addEventListener(
"input",
function(){


clearTimeout(searchTimer);

searchTimer =
setTimeout(function(){

filterForm.submit();

},500);

})

}
