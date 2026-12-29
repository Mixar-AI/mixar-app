/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <cassert>
using uint=unsigned;
enum {ID_TAG_UNDO_OLD_ID_REREAD_IN_PLACE=1,ID_RECALC_SYNC_TO_EVAL=2,ID_KE,ID_SCE,ID_OB};
#define ELEM(x,a,b) ((x)==(a) || (x)==(b))
struct ID {int tag=1,type=ID_SCE;uint recalc=8, tagged=0;int id_type(){return type;}};
struct bNodeTree {ID id;} tree;
struct Scene {ID id; bNodeTree *master_collection;};
namespace bke {bNodeTree *node_tree_from_id(ID *){return &tree;}}
template<class T> T id_cast(ID *p){return reinterpret_cast<T>(p);}
enum class UndoRereadTags { Components, Directional, IdenticalMesh };
bool armed;
UndoRereadTags policy = UndoRereadTags::Components;
UndoRereadTags BKE_undo_tabs_reread_tags(const ID &){return policy;}
bool BKE_undo_tabs_partial_active(){return armed;}
int keys;
void BKE_undo_tabs_tag_key_owner(int,ID&){++keys;}
uint BKE_undo_tabs_restore_flags(const ID&){return 6;}
void DEG_id_tag_update_ex(int,ID *id,uint flags){id->tagged=flags;}
void tag(ID *id){
 int bmain=0;
 do {
// TAG_RESTORED
 while(false);
}
int main(){
 bNodeTree collection;
 Scene scene{{},&collection};
 for (int i=0; i<2; ++i){
   armed=i;
   tag(&scene.id);
   uint expected=armed?14:10;
   assert(scene.id.tagged==expected && tree.id.tagged==expected && collection.id.tagged==expected);
   ID ob; ob.type=ID_OB; tag(&ob);
   ID key; key.type=ID_KE; tag(&key);assert(keys==i);
 }
 policy=UndoRereadTags::Directional;
 tag(&scene.id);
 assert(scene.id.tagged==10 && tree.id.tagged==10 && collection.id.tagged==10);
 policy=UndoRereadTags::IdenticalMesh;
 ID mesh; mesh.recalc=ID_RECALC_SYNC_TO_EVAL;
 tag(&mesh);
 assert(!mesh.recalc && !mesh.tagged);
 scene.id.tag=0;
 tag(&scene.id);
 assert(scene.id.tagged==8 && tree.id.tagged==8 && collection.id.tagged==8);
}
