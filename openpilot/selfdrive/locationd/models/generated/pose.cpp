#include "pose.h"

namespace {
#define DIM 18
#define EDIM 18
#define MEDIM 18
typedef void (*Hfun)(double *, double *, double *);
const static double MAHA_THRESH_4 = 7.814727903251177;
const static double MAHA_THRESH_10 = 7.814727903251177;
const static double MAHA_THRESH_13 = 7.814727903251177;
const static double MAHA_THRESH_14 = 7.814727903251177;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_6685180041052863003) {
   out_6685180041052863003[0] = delta_x[0] + nom_x[0];
   out_6685180041052863003[1] = delta_x[1] + nom_x[1];
   out_6685180041052863003[2] = delta_x[2] + nom_x[2];
   out_6685180041052863003[3] = delta_x[3] + nom_x[3];
   out_6685180041052863003[4] = delta_x[4] + nom_x[4];
   out_6685180041052863003[5] = delta_x[5] + nom_x[5];
   out_6685180041052863003[6] = delta_x[6] + nom_x[6];
   out_6685180041052863003[7] = delta_x[7] + nom_x[7];
   out_6685180041052863003[8] = delta_x[8] + nom_x[8];
   out_6685180041052863003[9] = delta_x[9] + nom_x[9];
   out_6685180041052863003[10] = delta_x[10] + nom_x[10];
   out_6685180041052863003[11] = delta_x[11] + nom_x[11];
   out_6685180041052863003[12] = delta_x[12] + nom_x[12];
   out_6685180041052863003[13] = delta_x[13] + nom_x[13];
   out_6685180041052863003[14] = delta_x[14] + nom_x[14];
   out_6685180041052863003[15] = delta_x[15] + nom_x[15];
   out_6685180041052863003[16] = delta_x[16] + nom_x[16];
   out_6685180041052863003[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_6581375254287717465) {
   out_6581375254287717465[0] = -nom_x[0] + true_x[0];
   out_6581375254287717465[1] = -nom_x[1] + true_x[1];
   out_6581375254287717465[2] = -nom_x[2] + true_x[2];
   out_6581375254287717465[3] = -nom_x[3] + true_x[3];
   out_6581375254287717465[4] = -nom_x[4] + true_x[4];
   out_6581375254287717465[5] = -nom_x[5] + true_x[5];
   out_6581375254287717465[6] = -nom_x[6] + true_x[6];
   out_6581375254287717465[7] = -nom_x[7] + true_x[7];
   out_6581375254287717465[8] = -nom_x[8] + true_x[8];
   out_6581375254287717465[9] = -nom_x[9] + true_x[9];
   out_6581375254287717465[10] = -nom_x[10] + true_x[10];
   out_6581375254287717465[11] = -nom_x[11] + true_x[11];
   out_6581375254287717465[12] = -nom_x[12] + true_x[12];
   out_6581375254287717465[13] = -nom_x[13] + true_x[13];
   out_6581375254287717465[14] = -nom_x[14] + true_x[14];
   out_6581375254287717465[15] = -nom_x[15] + true_x[15];
   out_6581375254287717465[16] = -nom_x[16] + true_x[16];
   out_6581375254287717465[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_7232364550086861046) {
   out_7232364550086861046[0] = 1.0;
   out_7232364550086861046[1] = 0.0;
   out_7232364550086861046[2] = 0.0;
   out_7232364550086861046[3] = 0.0;
   out_7232364550086861046[4] = 0.0;
   out_7232364550086861046[5] = 0.0;
   out_7232364550086861046[6] = 0.0;
   out_7232364550086861046[7] = 0.0;
   out_7232364550086861046[8] = 0.0;
   out_7232364550086861046[9] = 0.0;
   out_7232364550086861046[10] = 0.0;
   out_7232364550086861046[11] = 0.0;
   out_7232364550086861046[12] = 0.0;
   out_7232364550086861046[13] = 0.0;
   out_7232364550086861046[14] = 0.0;
   out_7232364550086861046[15] = 0.0;
   out_7232364550086861046[16] = 0.0;
   out_7232364550086861046[17] = 0.0;
   out_7232364550086861046[18] = 0.0;
   out_7232364550086861046[19] = 1.0;
   out_7232364550086861046[20] = 0.0;
   out_7232364550086861046[21] = 0.0;
   out_7232364550086861046[22] = 0.0;
   out_7232364550086861046[23] = 0.0;
   out_7232364550086861046[24] = 0.0;
   out_7232364550086861046[25] = 0.0;
   out_7232364550086861046[26] = 0.0;
   out_7232364550086861046[27] = 0.0;
   out_7232364550086861046[28] = 0.0;
   out_7232364550086861046[29] = 0.0;
   out_7232364550086861046[30] = 0.0;
   out_7232364550086861046[31] = 0.0;
   out_7232364550086861046[32] = 0.0;
   out_7232364550086861046[33] = 0.0;
   out_7232364550086861046[34] = 0.0;
   out_7232364550086861046[35] = 0.0;
   out_7232364550086861046[36] = 0.0;
   out_7232364550086861046[37] = 0.0;
   out_7232364550086861046[38] = 1.0;
   out_7232364550086861046[39] = 0.0;
   out_7232364550086861046[40] = 0.0;
   out_7232364550086861046[41] = 0.0;
   out_7232364550086861046[42] = 0.0;
   out_7232364550086861046[43] = 0.0;
   out_7232364550086861046[44] = 0.0;
   out_7232364550086861046[45] = 0.0;
   out_7232364550086861046[46] = 0.0;
   out_7232364550086861046[47] = 0.0;
   out_7232364550086861046[48] = 0.0;
   out_7232364550086861046[49] = 0.0;
   out_7232364550086861046[50] = 0.0;
   out_7232364550086861046[51] = 0.0;
   out_7232364550086861046[52] = 0.0;
   out_7232364550086861046[53] = 0.0;
   out_7232364550086861046[54] = 0.0;
   out_7232364550086861046[55] = 0.0;
   out_7232364550086861046[56] = 0.0;
   out_7232364550086861046[57] = 1.0;
   out_7232364550086861046[58] = 0.0;
   out_7232364550086861046[59] = 0.0;
   out_7232364550086861046[60] = 0.0;
   out_7232364550086861046[61] = 0.0;
   out_7232364550086861046[62] = 0.0;
   out_7232364550086861046[63] = 0.0;
   out_7232364550086861046[64] = 0.0;
   out_7232364550086861046[65] = 0.0;
   out_7232364550086861046[66] = 0.0;
   out_7232364550086861046[67] = 0.0;
   out_7232364550086861046[68] = 0.0;
   out_7232364550086861046[69] = 0.0;
   out_7232364550086861046[70] = 0.0;
   out_7232364550086861046[71] = 0.0;
   out_7232364550086861046[72] = 0.0;
   out_7232364550086861046[73] = 0.0;
   out_7232364550086861046[74] = 0.0;
   out_7232364550086861046[75] = 0.0;
   out_7232364550086861046[76] = 1.0;
   out_7232364550086861046[77] = 0.0;
   out_7232364550086861046[78] = 0.0;
   out_7232364550086861046[79] = 0.0;
   out_7232364550086861046[80] = 0.0;
   out_7232364550086861046[81] = 0.0;
   out_7232364550086861046[82] = 0.0;
   out_7232364550086861046[83] = 0.0;
   out_7232364550086861046[84] = 0.0;
   out_7232364550086861046[85] = 0.0;
   out_7232364550086861046[86] = 0.0;
   out_7232364550086861046[87] = 0.0;
   out_7232364550086861046[88] = 0.0;
   out_7232364550086861046[89] = 0.0;
   out_7232364550086861046[90] = 0.0;
   out_7232364550086861046[91] = 0.0;
   out_7232364550086861046[92] = 0.0;
   out_7232364550086861046[93] = 0.0;
   out_7232364550086861046[94] = 0.0;
   out_7232364550086861046[95] = 1.0;
   out_7232364550086861046[96] = 0.0;
   out_7232364550086861046[97] = 0.0;
   out_7232364550086861046[98] = 0.0;
   out_7232364550086861046[99] = 0.0;
   out_7232364550086861046[100] = 0.0;
   out_7232364550086861046[101] = 0.0;
   out_7232364550086861046[102] = 0.0;
   out_7232364550086861046[103] = 0.0;
   out_7232364550086861046[104] = 0.0;
   out_7232364550086861046[105] = 0.0;
   out_7232364550086861046[106] = 0.0;
   out_7232364550086861046[107] = 0.0;
   out_7232364550086861046[108] = 0.0;
   out_7232364550086861046[109] = 0.0;
   out_7232364550086861046[110] = 0.0;
   out_7232364550086861046[111] = 0.0;
   out_7232364550086861046[112] = 0.0;
   out_7232364550086861046[113] = 0.0;
   out_7232364550086861046[114] = 1.0;
   out_7232364550086861046[115] = 0.0;
   out_7232364550086861046[116] = 0.0;
   out_7232364550086861046[117] = 0.0;
   out_7232364550086861046[118] = 0.0;
   out_7232364550086861046[119] = 0.0;
   out_7232364550086861046[120] = 0.0;
   out_7232364550086861046[121] = 0.0;
   out_7232364550086861046[122] = 0.0;
   out_7232364550086861046[123] = 0.0;
   out_7232364550086861046[124] = 0.0;
   out_7232364550086861046[125] = 0.0;
   out_7232364550086861046[126] = 0.0;
   out_7232364550086861046[127] = 0.0;
   out_7232364550086861046[128] = 0.0;
   out_7232364550086861046[129] = 0.0;
   out_7232364550086861046[130] = 0.0;
   out_7232364550086861046[131] = 0.0;
   out_7232364550086861046[132] = 0.0;
   out_7232364550086861046[133] = 1.0;
   out_7232364550086861046[134] = 0.0;
   out_7232364550086861046[135] = 0.0;
   out_7232364550086861046[136] = 0.0;
   out_7232364550086861046[137] = 0.0;
   out_7232364550086861046[138] = 0.0;
   out_7232364550086861046[139] = 0.0;
   out_7232364550086861046[140] = 0.0;
   out_7232364550086861046[141] = 0.0;
   out_7232364550086861046[142] = 0.0;
   out_7232364550086861046[143] = 0.0;
   out_7232364550086861046[144] = 0.0;
   out_7232364550086861046[145] = 0.0;
   out_7232364550086861046[146] = 0.0;
   out_7232364550086861046[147] = 0.0;
   out_7232364550086861046[148] = 0.0;
   out_7232364550086861046[149] = 0.0;
   out_7232364550086861046[150] = 0.0;
   out_7232364550086861046[151] = 0.0;
   out_7232364550086861046[152] = 1.0;
   out_7232364550086861046[153] = 0.0;
   out_7232364550086861046[154] = 0.0;
   out_7232364550086861046[155] = 0.0;
   out_7232364550086861046[156] = 0.0;
   out_7232364550086861046[157] = 0.0;
   out_7232364550086861046[158] = 0.0;
   out_7232364550086861046[159] = 0.0;
   out_7232364550086861046[160] = 0.0;
   out_7232364550086861046[161] = 0.0;
   out_7232364550086861046[162] = 0.0;
   out_7232364550086861046[163] = 0.0;
   out_7232364550086861046[164] = 0.0;
   out_7232364550086861046[165] = 0.0;
   out_7232364550086861046[166] = 0.0;
   out_7232364550086861046[167] = 0.0;
   out_7232364550086861046[168] = 0.0;
   out_7232364550086861046[169] = 0.0;
   out_7232364550086861046[170] = 0.0;
   out_7232364550086861046[171] = 1.0;
   out_7232364550086861046[172] = 0.0;
   out_7232364550086861046[173] = 0.0;
   out_7232364550086861046[174] = 0.0;
   out_7232364550086861046[175] = 0.0;
   out_7232364550086861046[176] = 0.0;
   out_7232364550086861046[177] = 0.0;
   out_7232364550086861046[178] = 0.0;
   out_7232364550086861046[179] = 0.0;
   out_7232364550086861046[180] = 0.0;
   out_7232364550086861046[181] = 0.0;
   out_7232364550086861046[182] = 0.0;
   out_7232364550086861046[183] = 0.0;
   out_7232364550086861046[184] = 0.0;
   out_7232364550086861046[185] = 0.0;
   out_7232364550086861046[186] = 0.0;
   out_7232364550086861046[187] = 0.0;
   out_7232364550086861046[188] = 0.0;
   out_7232364550086861046[189] = 0.0;
   out_7232364550086861046[190] = 1.0;
   out_7232364550086861046[191] = 0.0;
   out_7232364550086861046[192] = 0.0;
   out_7232364550086861046[193] = 0.0;
   out_7232364550086861046[194] = 0.0;
   out_7232364550086861046[195] = 0.0;
   out_7232364550086861046[196] = 0.0;
   out_7232364550086861046[197] = 0.0;
   out_7232364550086861046[198] = 0.0;
   out_7232364550086861046[199] = 0.0;
   out_7232364550086861046[200] = 0.0;
   out_7232364550086861046[201] = 0.0;
   out_7232364550086861046[202] = 0.0;
   out_7232364550086861046[203] = 0.0;
   out_7232364550086861046[204] = 0.0;
   out_7232364550086861046[205] = 0.0;
   out_7232364550086861046[206] = 0.0;
   out_7232364550086861046[207] = 0.0;
   out_7232364550086861046[208] = 0.0;
   out_7232364550086861046[209] = 1.0;
   out_7232364550086861046[210] = 0.0;
   out_7232364550086861046[211] = 0.0;
   out_7232364550086861046[212] = 0.0;
   out_7232364550086861046[213] = 0.0;
   out_7232364550086861046[214] = 0.0;
   out_7232364550086861046[215] = 0.0;
   out_7232364550086861046[216] = 0.0;
   out_7232364550086861046[217] = 0.0;
   out_7232364550086861046[218] = 0.0;
   out_7232364550086861046[219] = 0.0;
   out_7232364550086861046[220] = 0.0;
   out_7232364550086861046[221] = 0.0;
   out_7232364550086861046[222] = 0.0;
   out_7232364550086861046[223] = 0.0;
   out_7232364550086861046[224] = 0.0;
   out_7232364550086861046[225] = 0.0;
   out_7232364550086861046[226] = 0.0;
   out_7232364550086861046[227] = 0.0;
   out_7232364550086861046[228] = 1.0;
   out_7232364550086861046[229] = 0.0;
   out_7232364550086861046[230] = 0.0;
   out_7232364550086861046[231] = 0.0;
   out_7232364550086861046[232] = 0.0;
   out_7232364550086861046[233] = 0.0;
   out_7232364550086861046[234] = 0.0;
   out_7232364550086861046[235] = 0.0;
   out_7232364550086861046[236] = 0.0;
   out_7232364550086861046[237] = 0.0;
   out_7232364550086861046[238] = 0.0;
   out_7232364550086861046[239] = 0.0;
   out_7232364550086861046[240] = 0.0;
   out_7232364550086861046[241] = 0.0;
   out_7232364550086861046[242] = 0.0;
   out_7232364550086861046[243] = 0.0;
   out_7232364550086861046[244] = 0.0;
   out_7232364550086861046[245] = 0.0;
   out_7232364550086861046[246] = 0.0;
   out_7232364550086861046[247] = 1.0;
   out_7232364550086861046[248] = 0.0;
   out_7232364550086861046[249] = 0.0;
   out_7232364550086861046[250] = 0.0;
   out_7232364550086861046[251] = 0.0;
   out_7232364550086861046[252] = 0.0;
   out_7232364550086861046[253] = 0.0;
   out_7232364550086861046[254] = 0.0;
   out_7232364550086861046[255] = 0.0;
   out_7232364550086861046[256] = 0.0;
   out_7232364550086861046[257] = 0.0;
   out_7232364550086861046[258] = 0.0;
   out_7232364550086861046[259] = 0.0;
   out_7232364550086861046[260] = 0.0;
   out_7232364550086861046[261] = 0.0;
   out_7232364550086861046[262] = 0.0;
   out_7232364550086861046[263] = 0.0;
   out_7232364550086861046[264] = 0.0;
   out_7232364550086861046[265] = 0.0;
   out_7232364550086861046[266] = 1.0;
   out_7232364550086861046[267] = 0.0;
   out_7232364550086861046[268] = 0.0;
   out_7232364550086861046[269] = 0.0;
   out_7232364550086861046[270] = 0.0;
   out_7232364550086861046[271] = 0.0;
   out_7232364550086861046[272] = 0.0;
   out_7232364550086861046[273] = 0.0;
   out_7232364550086861046[274] = 0.0;
   out_7232364550086861046[275] = 0.0;
   out_7232364550086861046[276] = 0.0;
   out_7232364550086861046[277] = 0.0;
   out_7232364550086861046[278] = 0.0;
   out_7232364550086861046[279] = 0.0;
   out_7232364550086861046[280] = 0.0;
   out_7232364550086861046[281] = 0.0;
   out_7232364550086861046[282] = 0.0;
   out_7232364550086861046[283] = 0.0;
   out_7232364550086861046[284] = 0.0;
   out_7232364550086861046[285] = 1.0;
   out_7232364550086861046[286] = 0.0;
   out_7232364550086861046[287] = 0.0;
   out_7232364550086861046[288] = 0.0;
   out_7232364550086861046[289] = 0.0;
   out_7232364550086861046[290] = 0.0;
   out_7232364550086861046[291] = 0.0;
   out_7232364550086861046[292] = 0.0;
   out_7232364550086861046[293] = 0.0;
   out_7232364550086861046[294] = 0.0;
   out_7232364550086861046[295] = 0.0;
   out_7232364550086861046[296] = 0.0;
   out_7232364550086861046[297] = 0.0;
   out_7232364550086861046[298] = 0.0;
   out_7232364550086861046[299] = 0.0;
   out_7232364550086861046[300] = 0.0;
   out_7232364550086861046[301] = 0.0;
   out_7232364550086861046[302] = 0.0;
   out_7232364550086861046[303] = 0.0;
   out_7232364550086861046[304] = 1.0;
   out_7232364550086861046[305] = 0.0;
   out_7232364550086861046[306] = 0.0;
   out_7232364550086861046[307] = 0.0;
   out_7232364550086861046[308] = 0.0;
   out_7232364550086861046[309] = 0.0;
   out_7232364550086861046[310] = 0.0;
   out_7232364550086861046[311] = 0.0;
   out_7232364550086861046[312] = 0.0;
   out_7232364550086861046[313] = 0.0;
   out_7232364550086861046[314] = 0.0;
   out_7232364550086861046[315] = 0.0;
   out_7232364550086861046[316] = 0.0;
   out_7232364550086861046[317] = 0.0;
   out_7232364550086861046[318] = 0.0;
   out_7232364550086861046[319] = 0.0;
   out_7232364550086861046[320] = 0.0;
   out_7232364550086861046[321] = 0.0;
   out_7232364550086861046[322] = 0.0;
   out_7232364550086861046[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_1386775795828257695) {
   out_1386775795828257695[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_1386775795828257695[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_1386775795828257695[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_1386775795828257695[3] = dt*state[12] + state[3];
   out_1386775795828257695[4] = dt*state[13] + state[4];
   out_1386775795828257695[5] = dt*state[14] + state[5];
   out_1386775795828257695[6] = state[6];
   out_1386775795828257695[7] = state[7];
   out_1386775795828257695[8] = state[8];
   out_1386775795828257695[9] = state[9];
   out_1386775795828257695[10] = state[10];
   out_1386775795828257695[11] = state[11];
   out_1386775795828257695[12] = state[12];
   out_1386775795828257695[13] = state[13];
   out_1386775795828257695[14] = state[14];
   out_1386775795828257695[15] = state[15];
   out_1386775795828257695[16] = state[16];
   out_1386775795828257695[17] = state[17];
}
void F_fun(double *state, double dt, double *out_199497328121039678) {
   out_199497328121039678[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_199497328121039678[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_199497328121039678[2] = 0;
   out_199497328121039678[3] = 0;
   out_199497328121039678[4] = 0;
   out_199497328121039678[5] = 0;
   out_199497328121039678[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_199497328121039678[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_199497328121039678[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_199497328121039678[9] = 0;
   out_199497328121039678[10] = 0;
   out_199497328121039678[11] = 0;
   out_199497328121039678[12] = 0;
   out_199497328121039678[13] = 0;
   out_199497328121039678[14] = 0;
   out_199497328121039678[15] = 0;
   out_199497328121039678[16] = 0;
   out_199497328121039678[17] = 0;
   out_199497328121039678[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_199497328121039678[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_199497328121039678[20] = 0;
   out_199497328121039678[21] = 0;
   out_199497328121039678[22] = 0;
   out_199497328121039678[23] = 0;
   out_199497328121039678[24] = 0;
   out_199497328121039678[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_199497328121039678[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_199497328121039678[27] = 0;
   out_199497328121039678[28] = 0;
   out_199497328121039678[29] = 0;
   out_199497328121039678[30] = 0;
   out_199497328121039678[31] = 0;
   out_199497328121039678[32] = 0;
   out_199497328121039678[33] = 0;
   out_199497328121039678[34] = 0;
   out_199497328121039678[35] = 0;
   out_199497328121039678[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_199497328121039678[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_199497328121039678[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_199497328121039678[39] = 0;
   out_199497328121039678[40] = 0;
   out_199497328121039678[41] = 0;
   out_199497328121039678[42] = 0;
   out_199497328121039678[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_199497328121039678[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_199497328121039678[45] = 0;
   out_199497328121039678[46] = 0;
   out_199497328121039678[47] = 0;
   out_199497328121039678[48] = 0;
   out_199497328121039678[49] = 0;
   out_199497328121039678[50] = 0;
   out_199497328121039678[51] = 0;
   out_199497328121039678[52] = 0;
   out_199497328121039678[53] = 0;
   out_199497328121039678[54] = 0;
   out_199497328121039678[55] = 0;
   out_199497328121039678[56] = 0;
   out_199497328121039678[57] = 1;
   out_199497328121039678[58] = 0;
   out_199497328121039678[59] = 0;
   out_199497328121039678[60] = 0;
   out_199497328121039678[61] = 0;
   out_199497328121039678[62] = 0;
   out_199497328121039678[63] = 0;
   out_199497328121039678[64] = 0;
   out_199497328121039678[65] = 0;
   out_199497328121039678[66] = dt;
   out_199497328121039678[67] = 0;
   out_199497328121039678[68] = 0;
   out_199497328121039678[69] = 0;
   out_199497328121039678[70] = 0;
   out_199497328121039678[71] = 0;
   out_199497328121039678[72] = 0;
   out_199497328121039678[73] = 0;
   out_199497328121039678[74] = 0;
   out_199497328121039678[75] = 0;
   out_199497328121039678[76] = 1;
   out_199497328121039678[77] = 0;
   out_199497328121039678[78] = 0;
   out_199497328121039678[79] = 0;
   out_199497328121039678[80] = 0;
   out_199497328121039678[81] = 0;
   out_199497328121039678[82] = 0;
   out_199497328121039678[83] = 0;
   out_199497328121039678[84] = 0;
   out_199497328121039678[85] = dt;
   out_199497328121039678[86] = 0;
   out_199497328121039678[87] = 0;
   out_199497328121039678[88] = 0;
   out_199497328121039678[89] = 0;
   out_199497328121039678[90] = 0;
   out_199497328121039678[91] = 0;
   out_199497328121039678[92] = 0;
   out_199497328121039678[93] = 0;
   out_199497328121039678[94] = 0;
   out_199497328121039678[95] = 1;
   out_199497328121039678[96] = 0;
   out_199497328121039678[97] = 0;
   out_199497328121039678[98] = 0;
   out_199497328121039678[99] = 0;
   out_199497328121039678[100] = 0;
   out_199497328121039678[101] = 0;
   out_199497328121039678[102] = 0;
   out_199497328121039678[103] = 0;
   out_199497328121039678[104] = dt;
   out_199497328121039678[105] = 0;
   out_199497328121039678[106] = 0;
   out_199497328121039678[107] = 0;
   out_199497328121039678[108] = 0;
   out_199497328121039678[109] = 0;
   out_199497328121039678[110] = 0;
   out_199497328121039678[111] = 0;
   out_199497328121039678[112] = 0;
   out_199497328121039678[113] = 0;
   out_199497328121039678[114] = 1;
   out_199497328121039678[115] = 0;
   out_199497328121039678[116] = 0;
   out_199497328121039678[117] = 0;
   out_199497328121039678[118] = 0;
   out_199497328121039678[119] = 0;
   out_199497328121039678[120] = 0;
   out_199497328121039678[121] = 0;
   out_199497328121039678[122] = 0;
   out_199497328121039678[123] = 0;
   out_199497328121039678[124] = 0;
   out_199497328121039678[125] = 0;
   out_199497328121039678[126] = 0;
   out_199497328121039678[127] = 0;
   out_199497328121039678[128] = 0;
   out_199497328121039678[129] = 0;
   out_199497328121039678[130] = 0;
   out_199497328121039678[131] = 0;
   out_199497328121039678[132] = 0;
   out_199497328121039678[133] = 1;
   out_199497328121039678[134] = 0;
   out_199497328121039678[135] = 0;
   out_199497328121039678[136] = 0;
   out_199497328121039678[137] = 0;
   out_199497328121039678[138] = 0;
   out_199497328121039678[139] = 0;
   out_199497328121039678[140] = 0;
   out_199497328121039678[141] = 0;
   out_199497328121039678[142] = 0;
   out_199497328121039678[143] = 0;
   out_199497328121039678[144] = 0;
   out_199497328121039678[145] = 0;
   out_199497328121039678[146] = 0;
   out_199497328121039678[147] = 0;
   out_199497328121039678[148] = 0;
   out_199497328121039678[149] = 0;
   out_199497328121039678[150] = 0;
   out_199497328121039678[151] = 0;
   out_199497328121039678[152] = 1;
   out_199497328121039678[153] = 0;
   out_199497328121039678[154] = 0;
   out_199497328121039678[155] = 0;
   out_199497328121039678[156] = 0;
   out_199497328121039678[157] = 0;
   out_199497328121039678[158] = 0;
   out_199497328121039678[159] = 0;
   out_199497328121039678[160] = 0;
   out_199497328121039678[161] = 0;
   out_199497328121039678[162] = 0;
   out_199497328121039678[163] = 0;
   out_199497328121039678[164] = 0;
   out_199497328121039678[165] = 0;
   out_199497328121039678[166] = 0;
   out_199497328121039678[167] = 0;
   out_199497328121039678[168] = 0;
   out_199497328121039678[169] = 0;
   out_199497328121039678[170] = 0;
   out_199497328121039678[171] = 1;
   out_199497328121039678[172] = 0;
   out_199497328121039678[173] = 0;
   out_199497328121039678[174] = 0;
   out_199497328121039678[175] = 0;
   out_199497328121039678[176] = 0;
   out_199497328121039678[177] = 0;
   out_199497328121039678[178] = 0;
   out_199497328121039678[179] = 0;
   out_199497328121039678[180] = 0;
   out_199497328121039678[181] = 0;
   out_199497328121039678[182] = 0;
   out_199497328121039678[183] = 0;
   out_199497328121039678[184] = 0;
   out_199497328121039678[185] = 0;
   out_199497328121039678[186] = 0;
   out_199497328121039678[187] = 0;
   out_199497328121039678[188] = 0;
   out_199497328121039678[189] = 0;
   out_199497328121039678[190] = 1;
   out_199497328121039678[191] = 0;
   out_199497328121039678[192] = 0;
   out_199497328121039678[193] = 0;
   out_199497328121039678[194] = 0;
   out_199497328121039678[195] = 0;
   out_199497328121039678[196] = 0;
   out_199497328121039678[197] = 0;
   out_199497328121039678[198] = 0;
   out_199497328121039678[199] = 0;
   out_199497328121039678[200] = 0;
   out_199497328121039678[201] = 0;
   out_199497328121039678[202] = 0;
   out_199497328121039678[203] = 0;
   out_199497328121039678[204] = 0;
   out_199497328121039678[205] = 0;
   out_199497328121039678[206] = 0;
   out_199497328121039678[207] = 0;
   out_199497328121039678[208] = 0;
   out_199497328121039678[209] = 1;
   out_199497328121039678[210] = 0;
   out_199497328121039678[211] = 0;
   out_199497328121039678[212] = 0;
   out_199497328121039678[213] = 0;
   out_199497328121039678[214] = 0;
   out_199497328121039678[215] = 0;
   out_199497328121039678[216] = 0;
   out_199497328121039678[217] = 0;
   out_199497328121039678[218] = 0;
   out_199497328121039678[219] = 0;
   out_199497328121039678[220] = 0;
   out_199497328121039678[221] = 0;
   out_199497328121039678[222] = 0;
   out_199497328121039678[223] = 0;
   out_199497328121039678[224] = 0;
   out_199497328121039678[225] = 0;
   out_199497328121039678[226] = 0;
   out_199497328121039678[227] = 0;
   out_199497328121039678[228] = 1;
   out_199497328121039678[229] = 0;
   out_199497328121039678[230] = 0;
   out_199497328121039678[231] = 0;
   out_199497328121039678[232] = 0;
   out_199497328121039678[233] = 0;
   out_199497328121039678[234] = 0;
   out_199497328121039678[235] = 0;
   out_199497328121039678[236] = 0;
   out_199497328121039678[237] = 0;
   out_199497328121039678[238] = 0;
   out_199497328121039678[239] = 0;
   out_199497328121039678[240] = 0;
   out_199497328121039678[241] = 0;
   out_199497328121039678[242] = 0;
   out_199497328121039678[243] = 0;
   out_199497328121039678[244] = 0;
   out_199497328121039678[245] = 0;
   out_199497328121039678[246] = 0;
   out_199497328121039678[247] = 1;
   out_199497328121039678[248] = 0;
   out_199497328121039678[249] = 0;
   out_199497328121039678[250] = 0;
   out_199497328121039678[251] = 0;
   out_199497328121039678[252] = 0;
   out_199497328121039678[253] = 0;
   out_199497328121039678[254] = 0;
   out_199497328121039678[255] = 0;
   out_199497328121039678[256] = 0;
   out_199497328121039678[257] = 0;
   out_199497328121039678[258] = 0;
   out_199497328121039678[259] = 0;
   out_199497328121039678[260] = 0;
   out_199497328121039678[261] = 0;
   out_199497328121039678[262] = 0;
   out_199497328121039678[263] = 0;
   out_199497328121039678[264] = 0;
   out_199497328121039678[265] = 0;
   out_199497328121039678[266] = 1;
   out_199497328121039678[267] = 0;
   out_199497328121039678[268] = 0;
   out_199497328121039678[269] = 0;
   out_199497328121039678[270] = 0;
   out_199497328121039678[271] = 0;
   out_199497328121039678[272] = 0;
   out_199497328121039678[273] = 0;
   out_199497328121039678[274] = 0;
   out_199497328121039678[275] = 0;
   out_199497328121039678[276] = 0;
   out_199497328121039678[277] = 0;
   out_199497328121039678[278] = 0;
   out_199497328121039678[279] = 0;
   out_199497328121039678[280] = 0;
   out_199497328121039678[281] = 0;
   out_199497328121039678[282] = 0;
   out_199497328121039678[283] = 0;
   out_199497328121039678[284] = 0;
   out_199497328121039678[285] = 1;
   out_199497328121039678[286] = 0;
   out_199497328121039678[287] = 0;
   out_199497328121039678[288] = 0;
   out_199497328121039678[289] = 0;
   out_199497328121039678[290] = 0;
   out_199497328121039678[291] = 0;
   out_199497328121039678[292] = 0;
   out_199497328121039678[293] = 0;
   out_199497328121039678[294] = 0;
   out_199497328121039678[295] = 0;
   out_199497328121039678[296] = 0;
   out_199497328121039678[297] = 0;
   out_199497328121039678[298] = 0;
   out_199497328121039678[299] = 0;
   out_199497328121039678[300] = 0;
   out_199497328121039678[301] = 0;
   out_199497328121039678[302] = 0;
   out_199497328121039678[303] = 0;
   out_199497328121039678[304] = 1;
   out_199497328121039678[305] = 0;
   out_199497328121039678[306] = 0;
   out_199497328121039678[307] = 0;
   out_199497328121039678[308] = 0;
   out_199497328121039678[309] = 0;
   out_199497328121039678[310] = 0;
   out_199497328121039678[311] = 0;
   out_199497328121039678[312] = 0;
   out_199497328121039678[313] = 0;
   out_199497328121039678[314] = 0;
   out_199497328121039678[315] = 0;
   out_199497328121039678[316] = 0;
   out_199497328121039678[317] = 0;
   out_199497328121039678[318] = 0;
   out_199497328121039678[319] = 0;
   out_199497328121039678[320] = 0;
   out_199497328121039678[321] = 0;
   out_199497328121039678[322] = 0;
   out_199497328121039678[323] = 1;
}
void h_4(double *state, double *unused, double *out_4886322307776152151) {
   out_4886322307776152151[0] = state[6] + state[9];
   out_4886322307776152151[1] = state[7] + state[10];
   out_4886322307776152151[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_8430312031969759150) {
   out_8430312031969759150[0] = 0;
   out_8430312031969759150[1] = 0;
   out_8430312031969759150[2] = 0;
   out_8430312031969759150[3] = 0;
   out_8430312031969759150[4] = 0;
   out_8430312031969759150[5] = 0;
   out_8430312031969759150[6] = 1;
   out_8430312031969759150[7] = 0;
   out_8430312031969759150[8] = 0;
   out_8430312031969759150[9] = 1;
   out_8430312031969759150[10] = 0;
   out_8430312031969759150[11] = 0;
   out_8430312031969759150[12] = 0;
   out_8430312031969759150[13] = 0;
   out_8430312031969759150[14] = 0;
   out_8430312031969759150[15] = 0;
   out_8430312031969759150[16] = 0;
   out_8430312031969759150[17] = 0;
   out_8430312031969759150[18] = 0;
   out_8430312031969759150[19] = 0;
   out_8430312031969759150[20] = 0;
   out_8430312031969759150[21] = 0;
   out_8430312031969759150[22] = 0;
   out_8430312031969759150[23] = 0;
   out_8430312031969759150[24] = 0;
   out_8430312031969759150[25] = 1;
   out_8430312031969759150[26] = 0;
   out_8430312031969759150[27] = 0;
   out_8430312031969759150[28] = 1;
   out_8430312031969759150[29] = 0;
   out_8430312031969759150[30] = 0;
   out_8430312031969759150[31] = 0;
   out_8430312031969759150[32] = 0;
   out_8430312031969759150[33] = 0;
   out_8430312031969759150[34] = 0;
   out_8430312031969759150[35] = 0;
   out_8430312031969759150[36] = 0;
   out_8430312031969759150[37] = 0;
   out_8430312031969759150[38] = 0;
   out_8430312031969759150[39] = 0;
   out_8430312031969759150[40] = 0;
   out_8430312031969759150[41] = 0;
   out_8430312031969759150[42] = 0;
   out_8430312031969759150[43] = 0;
   out_8430312031969759150[44] = 1;
   out_8430312031969759150[45] = 0;
   out_8430312031969759150[46] = 0;
   out_8430312031969759150[47] = 1;
   out_8430312031969759150[48] = 0;
   out_8430312031969759150[49] = 0;
   out_8430312031969759150[50] = 0;
   out_8430312031969759150[51] = 0;
   out_8430312031969759150[52] = 0;
   out_8430312031969759150[53] = 0;
}
void h_10(double *state, double *unused, double *out_625095657283700024) {
   out_625095657283700024[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_625095657283700024[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_625095657283700024[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_5683253705031317127) {
   out_5683253705031317127[0] = 0;
   out_5683253705031317127[1] = 9.8100000000000005*cos(state[1]);
   out_5683253705031317127[2] = 0;
   out_5683253705031317127[3] = 0;
   out_5683253705031317127[4] = -state[8];
   out_5683253705031317127[5] = state[7];
   out_5683253705031317127[6] = 0;
   out_5683253705031317127[7] = state[5];
   out_5683253705031317127[8] = -state[4];
   out_5683253705031317127[9] = 0;
   out_5683253705031317127[10] = 0;
   out_5683253705031317127[11] = 0;
   out_5683253705031317127[12] = 1;
   out_5683253705031317127[13] = 0;
   out_5683253705031317127[14] = 0;
   out_5683253705031317127[15] = 1;
   out_5683253705031317127[16] = 0;
   out_5683253705031317127[17] = 0;
   out_5683253705031317127[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_5683253705031317127[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_5683253705031317127[20] = 0;
   out_5683253705031317127[21] = state[8];
   out_5683253705031317127[22] = 0;
   out_5683253705031317127[23] = -state[6];
   out_5683253705031317127[24] = -state[5];
   out_5683253705031317127[25] = 0;
   out_5683253705031317127[26] = state[3];
   out_5683253705031317127[27] = 0;
   out_5683253705031317127[28] = 0;
   out_5683253705031317127[29] = 0;
   out_5683253705031317127[30] = 0;
   out_5683253705031317127[31] = 1;
   out_5683253705031317127[32] = 0;
   out_5683253705031317127[33] = 0;
   out_5683253705031317127[34] = 1;
   out_5683253705031317127[35] = 0;
   out_5683253705031317127[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_5683253705031317127[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_5683253705031317127[38] = 0;
   out_5683253705031317127[39] = -state[7];
   out_5683253705031317127[40] = state[6];
   out_5683253705031317127[41] = 0;
   out_5683253705031317127[42] = state[4];
   out_5683253705031317127[43] = -state[3];
   out_5683253705031317127[44] = 0;
   out_5683253705031317127[45] = 0;
   out_5683253705031317127[46] = 0;
   out_5683253705031317127[47] = 0;
   out_5683253705031317127[48] = 0;
   out_5683253705031317127[49] = 0;
   out_5683253705031317127[50] = 1;
   out_5683253705031317127[51] = 0;
   out_5683253705031317127[52] = 0;
   out_5683253705031317127[53] = 1;
}
void h_13(double *state, double *unused, double *out_7780495749097009920) {
   out_7780495749097009920[0] = state[3];
   out_7780495749097009920[1] = state[4];
   out_7780495749097009920[2] = state[5];
}
void H_13(double *state, double *unused, double *out_4596556568667235126) {
   out_4596556568667235126[0] = 0;
   out_4596556568667235126[1] = 0;
   out_4596556568667235126[2] = 0;
   out_4596556568667235126[3] = 1;
   out_4596556568667235126[4] = 0;
   out_4596556568667235126[5] = 0;
   out_4596556568667235126[6] = 0;
   out_4596556568667235126[7] = 0;
   out_4596556568667235126[8] = 0;
   out_4596556568667235126[9] = 0;
   out_4596556568667235126[10] = 0;
   out_4596556568667235126[11] = 0;
   out_4596556568667235126[12] = 0;
   out_4596556568667235126[13] = 0;
   out_4596556568667235126[14] = 0;
   out_4596556568667235126[15] = 0;
   out_4596556568667235126[16] = 0;
   out_4596556568667235126[17] = 0;
   out_4596556568667235126[18] = 0;
   out_4596556568667235126[19] = 0;
   out_4596556568667235126[20] = 0;
   out_4596556568667235126[21] = 0;
   out_4596556568667235126[22] = 1;
   out_4596556568667235126[23] = 0;
   out_4596556568667235126[24] = 0;
   out_4596556568667235126[25] = 0;
   out_4596556568667235126[26] = 0;
   out_4596556568667235126[27] = 0;
   out_4596556568667235126[28] = 0;
   out_4596556568667235126[29] = 0;
   out_4596556568667235126[30] = 0;
   out_4596556568667235126[31] = 0;
   out_4596556568667235126[32] = 0;
   out_4596556568667235126[33] = 0;
   out_4596556568667235126[34] = 0;
   out_4596556568667235126[35] = 0;
   out_4596556568667235126[36] = 0;
   out_4596556568667235126[37] = 0;
   out_4596556568667235126[38] = 0;
   out_4596556568667235126[39] = 0;
   out_4596556568667235126[40] = 0;
   out_4596556568667235126[41] = 1;
   out_4596556568667235126[42] = 0;
   out_4596556568667235126[43] = 0;
   out_4596556568667235126[44] = 0;
   out_4596556568667235126[45] = 0;
   out_4596556568667235126[46] = 0;
   out_4596556568667235126[47] = 0;
   out_4596556568667235126[48] = 0;
   out_4596556568667235126[49] = 0;
   out_4596556568667235126[50] = 0;
   out_4596556568667235126[51] = 0;
   out_4596556568667235126[52] = 0;
   out_4596556568667235126[53] = 0;
}
void h_14(double *state, double *unused, double *out_4335336223069588002) {
   out_4335336223069588002[0] = state[6];
   out_4335336223069588002[1] = state[7];
   out_4335336223069588002[2] = state[8];
}
void H_14(double *state, double *unused, double *out_5347523599674386854) {
   out_5347523599674386854[0] = 0;
   out_5347523599674386854[1] = 0;
   out_5347523599674386854[2] = 0;
   out_5347523599674386854[3] = 0;
   out_5347523599674386854[4] = 0;
   out_5347523599674386854[5] = 0;
   out_5347523599674386854[6] = 1;
   out_5347523599674386854[7] = 0;
   out_5347523599674386854[8] = 0;
   out_5347523599674386854[9] = 0;
   out_5347523599674386854[10] = 0;
   out_5347523599674386854[11] = 0;
   out_5347523599674386854[12] = 0;
   out_5347523599674386854[13] = 0;
   out_5347523599674386854[14] = 0;
   out_5347523599674386854[15] = 0;
   out_5347523599674386854[16] = 0;
   out_5347523599674386854[17] = 0;
   out_5347523599674386854[18] = 0;
   out_5347523599674386854[19] = 0;
   out_5347523599674386854[20] = 0;
   out_5347523599674386854[21] = 0;
   out_5347523599674386854[22] = 0;
   out_5347523599674386854[23] = 0;
   out_5347523599674386854[24] = 0;
   out_5347523599674386854[25] = 1;
   out_5347523599674386854[26] = 0;
   out_5347523599674386854[27] = 0;
   out_5347523599674386854[28] = 0;
   out_5347523599674386854[29] = 0;
   out_5347523599674386854[30] = 0;
   out_5347523599674386854[31] = 0;
   out_5347523599674386854[32] = 0;
   out_5347523599674386854[33] = 0;
   out_5347523599674386854[34] = 0;
   out_5347523599674386854[35] = 0;
   out_5347523599674386854[36] = 0;
   out_5347523599674386854[37] = 0;
   out_5347523599674386854[38] = 0;
   out_5347523599674386854[39] = 0;
   out_5347523599674386854[40] = 0;
   out_5347523599674386854[41] = 0;
   out_5347523599674386854[42] = 0;
   out_5347523599674386854[43] = 0;
   out_5347523599674386854[44] = 1;
   out_5347523599674386854[45] = 0;
   out_5347523599674386854[46] = 0;
   out_5347523599674386854[47] = 0;
   out_5347523599674386854[48] = 0;
   out_5347523599674386854[49] = 0;
   out_5347523599674386854[50] = 0;
   out_5347523599674386854[51] = 0;
   out_5347523599674386854[52] = 0;
   out_5347523599674386854[53] = 0;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_4, H_4, NULL, in_z, in_R, in_ea, MAHA_THRESH_4);
}
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_10, H_10, NULL, in_z, in_R, in_ea, MAHA_THRESH_10);
}
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_13, H_13, NULL, in_z, in_R, in_ea, MAHA_THRESH_13);
}
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_14, H_14, NULL, in_z, in_R, in_ea, MAHA_THRESH_14);
}
void pose_err_fun(double *nom_x, double *delta_x, double *out_6685180041052863003) {
  err_fun(nom_x, delta_x, out_6685180041052863003);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_6581375254287717465) {
  inv_err_fun(nom_x, true_x, out_6581375254287717465);
}
void pose_H_mod_fun(double *state, double *out_7232364550086861046) {
  H_mod_fun(state, out_7232364550086861046);
}
void pose_f_fun(double *state, double dt, double *out_1386775795828257695) {
  f_fun(state,  dt, out_1386775795828257695);
}
void pose_F_fun(double *state, double dt, double *out_199497328121039678) {
  F_fun(state,  dt, out_199497328121039678);
}
void pose_h_4(double *state, double *unused, double *out_4886322307776152151) {
  h_4(state, unused, out_4886322307776152151);
}
void pose_H_4(double *state, double *unused, double *out_8430312031969759150) {
  H_4(state, unused, out_8430312031969759150);
}
void pose_h_10(double *state, double *unused, double *out_625095657283700024) {
  h_10(state, unused, out_625095657283700024);
}
void pose_H_10(double *state, double *unused, double *out_5683253705031317127) {
  H_10(state, unused, out_5683253705031317127);
}
void pose_h_13(double *state, double *unused, double *out_7780495749097009920) {
  h_13(state, unused, out_7780495749097009920);
}
void pose_H_13(double *state, double *unused, double *out_4596556568667235126) {
  H_13(state, unused, out_4596556568667235126);
}
void pose_h_14(double *state, double *unused, double *out_4335336223069588002) {
  h_14(state, unused, out_4335336223069588002);
}
void pose_H_14(double *state, double *unused, double *out_5347523599674386854) {
  H_14(state, unused, out_5347523599674386854);
}
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
}

const EKF pose = {
  .name = "pose",
  .kinds = { 4, 10, 13, 14 },
  .feature_kinds = {  },
  .f_fun = pose_f_fun,
  .F_fun = pose_F_fun,
  .err_fun = pose_err_fun,
  .inv_err_fun = pose_inv_err_fun,
  .H_mod_fun = pose_H_mod_fun,
  .predict = pose_predict,
  .hs = {
    { 4, pose_h_4 },
    { 10, pose_h_10 },
    { 13, pose_h_13 },
    { 14, pose_h_14 },
  },
  .Hs = {
    { 4, pose_H_4 },
    { 10, pose_H_10 },
    { 13, pose_H_13 },
    { 14, pose_H_14 },
  },
  .updates = {
    { 4, pose_update_4 },
    { 10, pose_update_10 },
    { 13, pose_update_13 },
    { 14, pose_update_14 },
  },
  .Hes = {
  },
  .sets = {
  },
  .extra_routines = {
  },
};

ekf_lib_init(pose)
