/* Full YOLO-FastestV2 CPU baseline: every neural layer runs on Penguin.
 * No allocation, operating system, external DRAM, or host feature extractor.
 * Native and RV64 builds execute this same source. Atlas offload is separate.
 */
#include <stdint.h>
#include <stddef.h>
#include "model_generated.h"
#ifdef NATIVE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static uint8_t memory[0x180000];
#define VMEM memory
#else
#define VMEM ((uint8_t *)(uintptr_t)0x20000000)
extern int printf(const char *,...);
#endif
static uint32_t root_offset[NUM_TENSORS];
volatile uint32_t detector_layer,detector_done,detector_error;
volatile uint64_t detector_cycles;
static float bits_float(uint32_t v){union{uint32_t u;float f;}q={.u=v};return q.f;}
static uint32_t float_bits(float v){union{uint32_t u;float f;}q={.f=v};return q.u;}
static uint16_t bf16(float x){uint32_t u=float_bits(x);return (uint16_t)((u+0x7fff+((u>>16)&1))>>16);}
static float half(uint16_t h){uint32_t s=(uint32_t)(h&0x8000)<<16,e=(h>>10)&31,m=h&1023;if(e==0){if(!m)return bits_float(s);int shift=0;while(!(m&1024)){m<<=1;shift++;}return bits_float(s|((uint32_t)(113-shift)<<23)|((m&1023)<<13));}return bits_float(s|((e==31?255:e+112)<<23)|(m<<13));}
static void move_bytes(uint8_t *d,const uint8_t*s,uint32_t n){if(d<s){for(uint32_t i=0;i<n;i++)d[i]=s[i];}else if(d>s){for(uint32_t i=n;i;i--)d[i-1]=s[i-1];}}
static void copy_bytes(uint8_t*d,const uint8_t*s,uint32_t n){for(uint32_t i=0;i<n;i++)d[i]=s[i];}
static uint8_t* pointer(int id){const Tensor*t=&tensors[id];return VMEM+root_offset[t->root]+t->delta;}
static float get(int id,int i){const Tensor*t=&tensors[id];if(t->format==0)return ((uint8_t*)pointer(id))[i]*(1.f/255.f);return bits_float((uint32_t)((uint16_t*)pointer(id))[i]<<16);}
static float weight(const Layer*l,int i){if(l->format)return half(((const uint16_t*)(VMEM+l->weight))[i]);return ((const float*)(VMEM+l->weight))[i];}
static float bias(const Layer*l,int i){return l->bias<0?0:((const float*)(VMEM+l->bias))[i];}
/* Range-reduced exp, adequate for sigmoid/softmax; checked against CPU reference. */
static float exp_small(float x){if(x<-80)return 0;if(x>80)x=80;float z=x*1.4426950408889634f;int n=(int)z;if((float)n>z)n--;float r=x-(float)n*.6931471805599453f;
 float p=1+r*(1+r*(.5f+r*(.1666666667f+r*(.04166666667f+r*(.00833333333f+r*(.00138888889f+r*.00019841270f))))));return p*bits_float((uint32_t)(n+127)<<23);}
static float activate(float x,int a){if(a==1)return x>0?x:0;if(a==4)return 1.f/(1.f+exp_small(-x));return x;}
static float conv_pixel(const Layer*l,int input,int oc,int y,int x){const Tensor*t=&tensors[input];int in_group=t->c/l->group,out_group=tensors[l->out[0]].c/l->group;int start=(oc/out_group)*in_group;float sum=bias(l,oc);
 for(int ic=0;ic<in_group;ic++)for(int ky=0;ky<l->kh;ky++){int sy=y*l->sh+ky-l->pt;if(sy<0||sy>=t->h)continue;
 for(int kx=0;kx<l->kw;kx++){int sx=x*l->sw+kx-l->pl;if(sx<0||sx>=t->w)continue;
 int wi=((oc*in_group+ic)*l->kh+ky)*l->kw+kx;sum+=get(input,((start+ic)*t->h+sy)*t->w+sx)*weight(l,wi);}}
 return activate(sum,l->activation);}
static void conv(const Layer*l){int id=l->out[0];const Tensor*t=&tensors[id];uint16_t*out=(uint16_t*)pointer(id);
 for(int c=0;c<t->c;c++)for(int y=0;y<t->h;y++)for(int x=0;x<t->w;x++)out[(c*t->h+y)*t->w+x]=bf16(conv_pixel(l,l->in[0],c,y,x));}
static void fused_pool(const Layer*pool){const Layer*first=&layers[1];const Tensor*conv_shape=&tensors[first->out[0]];const Tensor*dest=&tensors[pool->out[0]];
 uint16_t*ring=(uint16_t*)(VMEM+SCRATCH_OFFSET),*out=(uint16_t*)pointer(pool->out[0]);int width=conv_shape->w,channels=conv_shape->c,done=-1;
 for(int oy=0;oy<dest->h;oy++){
 int bottom=oy*pool->sh-pool->pt+pool->kh-1;if(bottom>=conv_shape->h)bottom=conv_shape->h-1;
 while(done<bottom){done++;for(int c=0;c<channels;c++)for(int x=0;x<width;x++)ring[((done%pool->kh)*channels+c)*width+x]=bf16(conv_pixel(first,0,c,done,x));}
 for(int c=0;c<channels;c++)for(int ox=0;ox<dest->w;ox++){float best=-3.402823466e38f;
 for(int ky=0;ky<pool->kh;ky++){int y=oy*pool->sh-pool->pt+ky;if(y<0||y>=conv_shape->h)continue;
 for(int kx=0;kx<pool->kw;kx++){int x=ox*pool->sw-pool->pl+kx;if(x<0||x>=width)continue;float v=bits_float((uint32_t)ring[((y%pool->kh)*channels+c)*width+x]<<16);if(v>best)best=v;}}
 out[(c*dest->h+oy)*dest->w+ox]=bf16(best);}}}
static void concatenate(const Layer*l){uint8_t*out=pointer(l->out[0]);int off=0;for(int k=0;k<l->ni;k++){const Tensor*t=&tensors[l->in[k]];int n=t->c*t->h*t->w*2;copy_bytes(out+off,pointer(l->in[k]),n);off+=n;}}
static void shuffle(const Layer*l){const Tensor*t=&tensors[l->in[0]];int group=l->reverse?t->c/l->aux:l->aux,per=t->c/group,bytes=t->h*t->w*2;
 for(int i=0;i<group;i++)for(int j=0;j<per;j++)copy_bytes(pointer(l->out[0])+(group*j+i)*bytes,pointer(l->in[0])+(per*i+j)*bytes,bytes);}
static void resize_nearest(const Layer*l){const Tensor*i=&tensors[l->in[0]],*o=&tensors[l->out[0]];uint16_t*src=(uint16_t*)pointer(l->in[0]),*dst=(uint16_t*)pointer(l->out[0]);
 for(int c=0;c<o->c;c++)for(int y=0;y<o->h;y++)for(int x=0;x<o->w;x++)dst[(c*o->h+y)*o->w+x]=src[(c*i->h+y*i->h/o->h)*i->w+x*i->w/o->w];}
static void permute(const Layer*l){static const int axes[6][3]={{0,1,2},{0,2,1},{1,0,2},{1,2,0},{2,0,1},{2,1,0}};const Tensor*i=&tensors[l->in[0]],*o=&tensors[l->out[0]];
 uint16_t*src=(uint16_t*)pointer(l->in[0]),*dst=(uint16_t*)pointer(l->out[0]);const int*a=axes[l->aux];
 for(int c=0;c<o->c;c++)for(int y=0;y<o->h;y++)for(int x=0;x<o->w;x++){int q[3];q[a[0]]=c;q[a[1]]=y;q[a[2]]=x;dst[(c*o->h+y)*o->w+x]=src[(q[0]*i->h+q[1])*i->w+q[2]];}}
static void softmax_width(const Layer*l){const Tensor*t=&tensors[l->in[0]];uint16_t*out=(uint16_t*)pointer(l->out[0]);
 for(int r=0;r<t->c*t->h;r++){float best=-3.402823466e38f,sum=0;for(int x=0;x<t->w;x++){float v=get(l->in[0],r*t->w+x);if(v>best)best=v;}
 for(int x=0;x<t->w;x++)sum+=exp_small(get(l->in[0],r*t->w+x)-best);
 for(int x=0;x<t->w;x++)out[r*t->w+x]=bf16(exp_small(get(l->in[0],r*t->w+x)-best)/sum);}}
typedef struct{float x1,y1,x2,y2,score;int label;} Box;
static const float anchors[12]={12.64f,19.39f,37.88f,51.48f,55.71f,138.31f,126.91f,78.23f,131.57f,214.55f,279.92f,258.87f};
volatile uint32_t detector_box_count;
volatile Box detector_boxes[64];
static float maximum(float a,float b){return a>b?a:b;}
static float minimum(float a,float b){return a<b?a:b;}
static float overlap(const Box*a,const Box*b){float w=maximum(0,minimum(a->x2,b->x2)-maximum(a->x1,b->x1)),h=maximum(0,minimum(a->y2,b->y2)-maximum(a->y1,b->y1));float inter=w*h;float uni=(a->x2-a->x1)*(a->y2-a->y1)+(b->x2-b->x1)*(b->y2-b->y1)-inter;return uni>0?inter/uni:0;}
static void boxes(void){Box*all=(Box*)(VMEM+SCRATCH_OFFSET);int n=0;int heads[2]={HEAD0,HEAD1};
 for(int level=0;level<2;level++){int id=heads[level];const Tensor*t=&tensors[id];int gh=t->c,gw=t->h;float stride=(float)MODEL_SIZE/gw;
 for(int y=0;y<gh;y++)for(int x=0;x<gw;x++){int base=(y*gw+x)*95,label=0;float cls=get(id,base+15);for(int k=1;k<80;k++){float v=get(id,base+15+k);if(v>cls){cls=v;label=k;}}
 for(int a=0;a<3;a++){float score=cls*get(id,base+12+a);if(score<.3f)continue;if((n+1)*sizeof(Box)>65536){detector_error=20;return;}
 float cx=(get(id,base+a*4)*2-.5f+x)*stride,cy=(get(id,base+a*4+1)*2-.5f+y)*stride;
 float sw=get(id,base+a*4+2)*2,sh=get(id,base+a*4+3)*2;float w=sw*sw*anchors[level*6+a*2],h=sh*sh*anchors[level*6+a*2+1];
 all[n++]=(Box){cx-w/2,cy-h/2,cx+w/2,cy+h/2,score,label};}}}
 /* Descending score sort, then class-aware NMS (upstream threshold .25). */
 for(int i=1;i<n;i++){Box v=all[i];int j=i;while(j>0&&all[j-1].score<v.score){all[j]=all[j-1];j--;}all[j]=v;}
 int picked=0;for(int i=0;i<n&&picked<64;i++){int keep=1;for(int j=0;j<picked;j++){Box old=detector_boxes[j];if(all[i].label==old.label&&overlap(&all[i],&old)>.25f){keep=0;break;}}if(keep)detector_boxes[picked++]=all[i];}
 detector_box_count=picked;}
static int infer(void){int cmd=0;for(int i=0;i<NUM_LAYERS;i++){detector_layer=i;
 while(cmd<NUM_COMMANDS&&commands[cmd].at==i){const Command*c=&commands[cmd++];if(c->type)move_bytes(VMEM+c->dst,VMEM+c->src,c->bytes);root_offset[c->root]=c->dst;}
 const Layer*l=&layers[i];switch(l->type){case 0:case 4:case 7:case 11:break;case 1:case 2:conv(l);break;case 5:concatenate(l);break;case 6:shuffle(l);break;case 8:resize_nearest(l);break;case 9:permute(l);break;case 10:if(l->aux!=2)return 10;softmax_width(l);break;case 12:fused_pool(l);break;default:return 11;}
#ifdef NATIVE
 if(getenv("ATLAS_DUMP_LAYERS")&&l->type!=11){for(int b=0;b<l->no;b++){int id=l->out[b];char path[256];snprintf(path,sizeof(path),"%s/%03d.bin",getenv("ATLAS_DUMP_LAYERS"),id);FILE*f=fopen(path,"wb");if(!f)return 12;const Tensor*t=&tensors[id];fwrite(pointer(id),t->format?2:1,t->c*t->h*t->w,f);fclose(f);}}
#endif
 }boxes();return detector_error;}
#ifdef NATIVE
int main(int argc,char**argv){if(argc!=4){fprintf(stderr,"weights.bin image-chw-u8.bin output-prefix required\n");return 2;}FILE*f=fopen(argv[1],"rb");if(!f)return 3;if(fread(VMEM,1,WEIGHTS_BYTES,f)!=WEIGHTS_BYTES)return 4;fclose(f);
 const Command*input=&commands[0];f=fopen(argv[2],"rb");if(!f)return 5;if(fread(VMEM+input->dst,1,3*MODEL_SIZE*MODEL_SIZE,f)!=3*MODEL_SIZE*MODEL_SIZE)return 6;fclose(f);
 int error=infer();if(error){fprintf(stderr,"error %d at layer %u\n",error,detector_layer);return error;}
 for(int level=0;level<2;level++){int id=level?HEAD1:HEAD0;const Tensor*t=&tensors[id];char name[512];snprintf(name,sizeof(name),"%s-head%d.bin",argv[3],level);f=fopen(name,"wb");if(!f)return 7;fwrite(pointer(id),2,t->c*t->h*t->w,f);fclose(f);}
 printf("{\"backend\":\"native C, same code as chip firmware\",\"boxes\":[");for(unsigned j=0;j<detector_box_count;j++){Box b=detector_boxes[j];printf("%s{\"class_id\":%d,\"score\":%.8f,\"xyxy\":[%.5f,%.5f,%.5f,%.5f]}",j?",":"",b.label,b.score,b.x1,b.y1,b.x2,b.y2);}printf("]}\n");return 0;}
#else
int main(void){uint64_t start;__asm__ volatile("rdcycle %0":"=r"(start));detector_error=infer();uint64_t end;__asm__ volatile("rdcycle %0":"=r"(end));detector_cycles=end-start;__asm__ volatile("fence iorw,iorw":::"memory");detector_done=0x594f4c4f;printf("YOLO_DONE status=%u boxes=%u\n",detector_error,detector_box_count);
 for(unsigned j=0;j<detector_box_count;j++){Box b=detector_boxes[j];printf("BOX cls=%u score_milli=%u x1=%d y1=%d x2=%d y2=%d\n",b.label,(unsigned)(b.score*1000),(int)b.x1,(int)b.y1,(int)b.x2,(int)b.y2);}return detector_error;}
#endif
